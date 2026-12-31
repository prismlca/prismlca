"""``/api/v1/orchestration`` routes of runs that build models: runs, tasks, attempts, the provisioning
journal, bindings, assumptions and decision needs (runs.py, bindings.py, worker_notes.py, briefing.py).

The worker in the main process calls these with its reservation token; while it holds the workspace,
every other caller's write is refused (orchestration/deps.py). All routes are sync: they take
the orchestration file's lock, and publishing also the workspace's locks, which never block the event loop.
"""
from __future__ import annotations

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from prism_lca import _log
from prism_lca.engine import model_fingerprint, reservation
from prism_lca.orchestration import (
    bindings,
    briefing,
    family_report,
    knowledge_conflicts,
    ledger,
    maintenance,
    model_past,
    product_doubts,
    run_health,
    runs,
    task_retry,
    worker_notes,
)
from prism_lca.orchestration.deps import DEPENDENCIES
from prism_lca.orchestration.knowledge_routes import PilotChoice, Shown, ShownEntry

router = APIRouter(prefix="/orchestration", tags=["orchestration"], dependencies=DEPENDENCIES)


class ShownRun(BaseModel):
    """What the start dialog said the run would build: how many products, and its pilots in their order."""
    products: int
    pilots: list[str] = Field(max_length=5000)


class RunBody(BaseModel):
    product_ids: list[str] = Field(min_length=1, max_length=5000)
    title: str = Field(default="", max_length=200)  # empty: the portfolio's name
    settings: dict[str, Any] = Field(default_factory=dict)
    pilots: list[PilotChoice] = Field(default_factory=list, max_length=5000)
    shown: ShownRun | None = None


class RunStateBody(BaseModel):
    to: Literal["interrupted", "running", "cancelled"]
    note: str | None = Field(default=None, max_length=500)
    rule: str | None = Field(default=None, max_length=40)  # why it pauses (runs.PAUSE_RULES)


class LedgerBody(BaseModel):
    request_id: str | None = Field(default=None, max_length=80)
    leg: str = Field(default="main", max_length=20)
    model: str = Field(default="", max_length=200)
    cost_usd: float = 0.0
    prompt: int = 0
    cached: int = 0
    completion: int = 0


class LeaseBody(BaseModel):
    lease: int


class MoveBody(LeaseBody):
    expect: list[str] = Field(min_length=1)
    to: str
    note: str | None = Field(default=None, max_length=2000)
    result: Literal["done", "deferred"] | None = None


class AttemptBody(LeaseBody):
    turn_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,60}$")
    chat_id: str = Field(min_length=1, max_length=120)


class AttemptRefBody(LeaseBody):
    attempt_id: str


class GateBody(AttemptRefBody):
    report: dict[str, Any]
    signals: dict[str, Any] | None = None   # what the gates measured, for the review priority (review.py)


class PublishBody(GateBody, Shown):
    #: The knowledge entries the attempt read, as its tool counted what reached the model (knowledge_seen.py);
    #: what is not listed stays open for the model.
    shown: list[ShownEntry] = Field(default_factory=list, max_length=5000)


class EndBody(BaseModel):
    outcome: str = Field(max_length=40)
    cost_usd: float = 0.0


class KnowledgeAnswer(BaseModel):
    """A knowledge re-check worker's answer for one entry it was handed (knowledge_seen.py)."""
    id: str = Field(max_length=40)
    version: int
    result: Literal["applied", "satisfied", "not_applicable", "unclear"]
    reason: str = Field(default="", max_length=1000)
    #: With ``unclear``: what the entry contradicts — other entries, profile settings, fixed rules
    #: (knowledge_conflicts.py). Left out when it contradicts nothing.
    conflicts_with: list[str] = Field(default_factory=list, max_length=knowledge_conflicts.MAX_NAMED)


class CopiedConcern(BaseModel):
    """What the worker of a copied model said to one concern about the model it was copied from."""
    concern: str = Field(max_length=500)
    #: ``unanswered``: asked, and the worker finished without saying.
    result: Literal["holds", "settled", "unanswered"]
    reason: str = Field(default="", max_length=1000)


class FinishBody(BaseModel):
    status: str
    summary: str = Field(default="", max_length=4000)
    self_score: int | None = Field(default=None, ge=0, le=100)
    #: What the person who decides on the model has to know about it, one sentence each; usually few or none.
    concerns: list[Annotated[str, Field(max_length=500)]] = Field(default_factory=list, max_length=4)
    copied_concerns: list[CopiedConcern] = Field(default_factory=list, max_length=4)
    open_points: list[str] = Field(default_factory=list, max_length=30)
    knowledge: list[KnowledgeAnswer] = Field(default_factory=list, max_length=500)


class OperationBody(BaseModel):
    kind: Literal["provision"]
    target: dict[str, Any]


class CloseBody(BaseModel):
    state: Literal["done", "conflict"]
    note: str | None = Field(default=None, max_length=2000)


class BindBody(LeaseBody):
    database: str = Field(min_length=1, max_length=200)
    birth: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")


class AssumeBody(BaseModel):
    target: dict[str, Any]
    statement: str = Field(min_length=1, max_length=2000)
    value: float | None = None
    unit: str | None = Field(default=None, max_length=40)
    #: The plausible range of value, in its unit, with where the bounds come from (assumption_range.py).
    low: float | None = None
    high: float | None = None
    range_basis: str | None = Field(default=None, max_length=500)
    basis: str = Field(default="", max_length=2000)
    knowledge_id: str | None = Field(default=None, max_length=60)
    adapts: str | None = Field(default=None, max_length=20)  # the marker of an inherited assumption


class DropBody(BaseModel):
    marker: str = Field(min_length=1, max_length=20)
    reason: str = Field(min_length=1, max_length=2000)


class DecisionBody(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    affects: str = Field(default="", max_length=2000)
    consequence: str = Field(default="", max_length=2000)
    options: list[str] = Field(default_factory=list, max_length=10)
    info_needed: str = Field(default="", max_length=2000)
    same_as: str | None = Field(default=None, max_length=40)       # an open need of the family: the same choice
    distinct_from: list[str] = Field(default_factory=list, max_length=10)


class DoubtBody(BaseModel):
    field: str = Field(min_length=1, max_length=200)
    likely: str = Field(min_length=1, max_length=product_doubts.MAX_LIKELY)
    reason: str = Field(min_length=1, max_length=product_doubts.MAX_REASON)


class WrongFamilyBody(BaseModel):
    attempt_id: str = Field(min_length=1, max_length=80)
    family: str = Field(default="", max_length=200)            # the family it belongs to; "none" or empty: none fits
    reason: str = Field(min_length=1, max_length=4000)
    check: bool = False                                        # only whether it may: before the model is deleted


# -- runs ----------------------------------------------------------------------------------------------
@router.post("/portfolios/{portfolio_id}/runs", summary="Start a run that builds models for products")
def create_run(portfolio_id: str, body: RunBody) -> dict:
    return runs.create_run(portfolio_id, body.product_ids, body.title, body.settings,
                           [c.model_dump() for c in body.pilots], body.shown and body.shown.model_dump())


@router.get("/portfolios/{portfolio_id}/runs", summary="The portfolio's runs, newest first")
def list_runs(portfolio_id: str) -> dict:
    return {"runs": runs.list_runs(portfolio_id), **ledger.of_portfolio(portfolio_id)}


@router.get("/runs/{run_id}", summary="A run with its counts per task state, and its tasks unless left out")
def get_run(run_id: str, tasks: bool = True) -> dict:
    return runs.get_run(run_id, with_tasks=tasks)


@router.get("/runs/{run_id}/tasks", summary="One page of a run's products, all or one group of the board")
def run_tasks(
    run_id: str,
    show: Literal["all", "working", "attention", "waiting", "finished", "other"] = "all",
    q: str | None = Query(default=None, max_length=200),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=runs.MAX_TASK_PAGE),
) -> dict:
    return runs.task_page(run_id, show, q, offset, limit)


@router.post("/runs/{run_id}/state", summary="Stop, resume or cancel a run")
def set_run_state(run_id: str, body: RunStateBody) -> dict:
    out = runs.set_run_state(run_id, body.to, body.note, body.rule)
    if body.to == "cancelled":
        maintenance.ended_run(run_id)
    return out


@router.get("/runs/{run_id}/health", summary="How the run is going, and whether a rule says it should pause")
def run_health_of(run_id: str) -> dict:
    return run_health.health(run_id)


@router.post("/runs/sweep", summary="After a restart: what a worker was in the middle of is interrupted")
def sweep() -> dict:
    return runs.sweep_after_restart()


@router.post("/runs/{run_id}/next", summary="Take the run's next queued task")
def take_next(run_id: str) -> dict:
    return {"task": runs.take_next(run_id)}


# -- tasks ---------------------------------------------------------------------------------------------
@router.get("/tasks/{task_id}", summary="A task with its attempts and decision needs")
def get_task(task_id: str) -> dict:
    return runs.get_task(task_id)


@router.post("/tasks/{task_id}/move", summary="Move a task the caller holds to another state")
def move_task(task_id: str, body: MoveBody) -> dict:
    fields = {k: v for k, v in (("note", body.note), ("result", body.result)) if v is not None}
    moved = runs.move_task(task_id, body.lease, body.expect, body.to, **fields)
    maintenance.ended(task_id)
    return {"moved": moved}


@router.post("/tasks/{task_id}/take-over", summary="A person takes the task's model; the task ends here")
def take_over(task_id: str) -> dict:
    out = runs.take_over(task_id)
    maintenance.ended(task_id)
    return out


@router.post("/tasks/{task_id}/retry", summary="Try a product again that stopped before a worker began on it")
def retry_task(task_id: str) -> dict:
    return task_retry.retry(task_id)


@router.get("/tasks/{task_id}/briefing", summary="What the task's next attempt is briefed with")
def get_briefing(task_id: str) -> dict:
    return briefing.for_task(task_id)


@router.get("/tasks/{task_id}/knowledge", summary="Knowledge entries for the task's product")
def search_knowledge(task_id: str, query: str | None = Query(default=None, max_length=300),
                     family: str | None = Query(default=None, max_length=200)) -> dict:
    return {"entries": briefing.search_knowledge(task_id, query, family)}


@router.post("/tasks/{task_id}/attempts", summary="Start the task's next attempt under a chosen turn id")
def start_attempt(task_id: str, body: AttemptBody) -> dict:
    return runs.start_attempt(task_id, body.lease, body.turn_id, body.chat_id)


@router.post("/tasks/{task_id}/after-turn", summary="Move the task on from its attempt's own finish")
def after_turn(task_id: str, body: AttemptRefBody) -> dict:
    out = runs.after_turn(task_id, body.lease, body.attempt_id)
    maintenance.ended(task_id)
    return out


@router.post("/tasks/{task_id}/gate-failed", summary="The gates refused the attempt")
def gate_failed(task_id: str, body: GateBody) -> dict:
    out = runs.gate_failed(task_id, body.lease, body.attempt_id, body.report)
    maintenance.ended(task_id)
    return out


@router.post("/tasks/{task_id}/publish", summary="Publish the task's model for review, if it still holds")
def publish(task_id: str, body: PublishBody) -> dict:
    """Inside the run's commit boundary: the fingerprint is computed and the binding written with nothing
    able to change the workspace in between."""
    methods = briefing.methods_of_task(task_id) or None
    binding = bindings.binding_of_task(task_id)
    if binding is None:
        return bindings.publish(task_id, body.lease, body.attempt_id, {}, body.report, body.signals)  # refuses
    with reservation.boundary():
        fingerprint = model_fingerprint.compute(binding["database"], methods)
        out = {
            **bindings.publish(task_id, body.lease, body.attempt_id, fingerprint, body.report, body.signals,
                               body.read()),
            "fingerprint": fingerprint.get("fingerprint"),
        }
        # An AI worker maintaining a model for a work order: changed or not, by its content against the backup.
        if runs.get_task(task_id).get("strategy") == "agent" and (kept := maintenance.after_agent_publish(
                task_id, model_fingerprint.content_digest(binding["database"]))):
            out["binding_state"] = kept
        return out


@router.post("/tasks/{task_id}/operations", summary="Write a deterministic step down before it runs")
def plan_operation(task_id: str, body: OperationBody) -> dict:
    return bindings.plan_operation(task_id, body.kind, body.target)


@router.post("/operations/{op_id}/close", summary="A journaled step is done, or in conflict")
def close_operation(op_id: str, body: CloseBody) -> dict:
    return bindings.close_operation(op_id, body.state, body.note)


@router.post("/tasks/{task_id}/bind", summary="Bind the task's product to its model")
def bind(task_id: str, body: BindBody) -> dict:
    return bindings.bind(task_id, body.lease, body.database, body.birth)


@router.get("/tasks/{task_id}/binding", summary="The task's binding, if it has one")
def get_binding(task_id: str) -> dict:
    return {"binding": bindings.binding_of_task(task_id)}


@router.get("/tasks/{task_id}/opened", summary="The datasets opened by those who built the task's model before")
def opened_before(task_id: str) -> dict:
    return model_past.opened(task_id)


@router.get("/tasks/{task_id}/assumptions", summary="The assumptions the task's attempts recorded")
def list_assumptions(task_id: str) -> dict:
    return {"assumptions": worker_notes.assumptions_of_task(task_id)}


# -- attempts ------------------------------------------------------------------------------------------
@router.post("/attempts/{attempt_id}/end", summary="The attempt's turn is over")
def end_attempt(attempt_id: str, body: EndBody) -> dict:
    return runs.end_attempt(attempt_id, body.outcome, body.cost_usd)


@router.post("/attempts/{attempt_id}/finish", summary="The worker's finish, for this attempt")
def finish(attempt_id: str, body: FinishBody) -> dict:
    payload = body.model_dump(exclude={"status"})
    # The methods the worker's review relied on, as they are now: publishing compares (bindings.publish).
    task_id = runs.task_of_attempt(attempt_id)
    methods = briefing.methods_of_task(task_id) or None
    try:
        payload["methods_hash"] = model_fingerprint.methods_digest(methods)
    except Exception as exc:  # noqa: BLE001 - a stamp that cannot be taken must not refuse the finish
        _log.swallowed(exc, "run_routes.finish methods_hash")
    return runs.record_finish(attempt_id, body.status, payload)


@router.post("/attempts/{attempt_id}/ledger", summary="Book one provider request of the attempt")
def book(attempt_id: str, body: LedgerBody) -> dict:
    return ledger.book(attempt_id, body.model_dump())


@router.post("/attempts/{attempt_id}/assumptions", summary="Record an assumption (pending until in the model)")
def assume(attempt_id: str, body: AssumeBody) -> dict:
    extra = body.model_dump(include={"value", "unit", "low", "high", "range_basis", "basis", "knowledge_id", "adapts"},
                            exclude_none=True)
    return worker_notes.add_assumption(attempt_id, body.target, body.statement, extra)


@router.post("/attempts/{attempt_id}/assumptions/drop", summary="An assumption of the model does not hold here")
def drop_assumption(attempt_id: str, body: DropBody) -> dict:
    return worker_notes.drop_assumption(attempt_id, body.marker, body.reason)


@router.post("/assumptions/{assumption_id}/rendered", summary="The assumption's block is in the model")
def rendered(assumption_id: str) -> dict:
    return worker_notes.mark_rendered(assumption_id)


@router.post("/attempts/{attempt_id}/decisions", summary="Record a decision need")
def need_decision(attempt_id: str, body: DecisionBody) -> dict:
    return worker_notes.add_decision_need(
        attempt_id, body.question, body.model_dump(exclude={"question", "same_as", "distinct_from"}),
        same_as=body.same_as, distinct_from=body.distinct_from)


@router.post("/attempts/{attempt_id}/doubts", summary="Report a delivered value of the product that looks wrong")
def doubt_data(attempt_id: str, body: DoubtBody) -> dict:
    return worker_notes.add_doubt(attempt_id, body.field, body.likely, body.reason)


@router.post("/tasks/{task_id}/wrong-family", summary="The product belongs to another family: the task waits for a person")
def wrong_family(task_id: str, body: WrongFamilyBody) -> dict:
    return family_report.report(task_id, body.attempt_id, body.family, body.reason, body.check)
