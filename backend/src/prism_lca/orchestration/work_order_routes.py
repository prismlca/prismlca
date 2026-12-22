"""``/api/v1/orchestration`` routes of work orders: the filter and its preview, the draft, the dry run, the start,
and — for the main process carrying a maintenance run out — each target's journal, end, and restore
(selection.py, work_orders.py, maintenance.py). Sync routes: they take the orchestration file's lock, and the end
of a target also the workspace's commit boundary, which never block the event loop."""
from __future__ import annotations

import json
from typing import Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from prism_lca.engine import reservation
from prism_lca.orchestration import briefing, knowledge_recheck, maintenance, selection, work_orders
from prism_lca.orchestration import work_plan as wp
from prism_lca.orchestration.deps import DEPENDENCIES

router = APIRouter(prefix="/orchestration", tags=["orchestration"], dependencies=DEPENDENCIES)


# -- the filter -----------------------------------------------------------------------------------------
@router.get("/filter", summary="The fields a product filter can use, and the schema of a plan")
def filter_fields() -> dict:
    return {"fields": selection.fields(), "plan_schema": wp.schema()}


class PlanBody(BaseModel):
    plan: dict[str, Any]


@router.post("/plan/check", summary="Whether a plan is valid, and its canonical form (writes nothing)")
def check_plan(body: PlanBody) -> dict:
    return {"plan": json.loads(wp.canonical(wp.parse(body.plan)))}


# A GET: it reads the products and brings the model index up to date, a cache — never refused while a run works.
@router.get("/portfolios/{portfolio_id}/selection", summary="Which products a filter selects, and the undecidable")
def preview(portfolio_id: str, text: str = Query(max_length=2000)) -> dict:
    return selection.preview(portfolio_id, text)


# -- the draft ------------------------------------------------------------------------------------------
class OrderBody(BaseModel):
    title: str = Field(default="", max_length=200)
    selection: str = Field(default="", max_length=2000)
    intent: str = Field(default="", max_length=4000)
    plan: dict[str, Any] | None = None


class OrderUpdate(BaseModel):
    title: str | None = Field(default=None, max_length=200)
    selection: str | None = Field(default=None, max_length=2000)
    intent: str | None = Field(default=None, max_length=4000)
    plan: dict[str, Any] | None = None
    #: Take the plan away: every target then goes to the AI worker with the change in words.
    clear_plan: bool = False
    ambiguous: Literal["decide", "agent"] | None = None


@router.get("/portfolios/{portfolio_id}/work-orders", summary="The portfolio's work orders")
def listing(portfolio_id: str) -> list[dict]:
    return work_orders.listing(portfolio_id)


@router.post("/portfolios/{portfolio_id}/work-orders", summary="Create a work order (a draft)")
def create(portfolio_id: str, body: OrderBody) -> dict:
    return work_orders.create(portfolio_id, body.title, selection_text=body.selection, intent=body.intent,
                              plan=body.plan)


@router.post("/portfolios/{portfolio_id}/work-orders/knowledge",
             summary="The draft that checks models against knowledge they have not seen: the waiting one, or a new one")
def knowledge_draft(portfolio_id: str) -> dict:
    return work_orders.get(knowledge_recheck.draft(portfolio_id))


@router.get("/work-orders/{order_id}", summary="A work order with its counts and first page of targets")
def get(order_id: str) -> dict:
    return work_orders.get(order_id)


@router.get("/work-orders/{order_id}/targets", summary="A page of the order's targets and what each came to")
def targets(order_id: str,
            verdict: Literal["would_change", "unchanged", "no_match", "ambiguous", "not_ready"] | None = None,
            outcome: Literal["changed", "unchanged", "skipped", "needs_decision", "failed"] | None = None,
            q: str | None = Query(None, max_length=200), precheck: Literal["nothing", "work"] | None = None,
            offset: int = Query(0, ge=0), limit: int = Query(work_orders.TARGET_PAGE, ge=1, le=500)) -> dict:
    return work_orders.targets(order_id, verdict=verdict, outcome=outcome, q=q, precheck=precheck, offset=offset, limit=limit)


@router.post("/work-orders/{order_id}", summary="Change a draft work order")
def update(order_id: str, body: OrderUpdate) -> dict:
    return work_orders.update(order_id, title=body.title, selection_text=body.selection, intent=body.intent,
                              plan=body.plan, ambiguous=body.ambiguous, clear_plan=body.clear_plan)


@router.post("/work-orders/{order_id}/cancel", summary="Cancel a draft work order")
def cancel(order_id: str) -> dict:
    return work_orders.cancel(order_id)


@router.post("/work-orders/{order_id}/dry-run", summary="Materialize the plan per target; writes no model")
def dry_run(order_id: str) -> dict:
    return work_orders.run_dry(order_id)


class AnswerBody(BaseModel):
    kind: Literal["option", "agent", "skip"]
    database: str | None = Field(default=None, max_length=300)
    code: str | None = Field(default=None, max_length=300)


@router.post("/work-orders/{order_id}/targets/{product_id}/answer", summary="Answer an ambiguous target")
def answer(order_id: str, product_id: str, body: AnswerBody) -> dict:
    return work_orders.answer(order_id, product_id, body.model_dump(exclude_none=True))


class StartBody(BaseModel):
    settings: dict[str, Any] = Field(default_factory=dict)
    ai_targets: int | None = Field(None, ge=0, description="How many targets go to an AI worker by what the person "
                                   "was shown before the start; the start is refused when more would go now")
    queued_targets: int | None = Field(None, ge=0, description="How many targets the run takes in all by what was "
                                       "shown (they share the AI worker's requests); refused when more would now")

    def shown(self) -> tuple[int, int | None] | None:
        return None if self.ai_targets is None else (self.ai_targets, self.queued_targets)


@router.get("/work-orders/{order_id}/start-preview",
            summary="How many targets a start would hand to an AI worker, and how many to the plan; writes nothing")
def start_preview(order_id: str, follow: bool = False) -> dict:
    return work_orders.start_preview(order_id, follow)


@router.post("/work-orders/{order_id}/start", summary="Freeze the dry run's targets and start the run")
def start(order_id: str, body: StartBody) -> dict:
    return work_orders.start(order_id, body.settings, body.shown())


@router.post("/work-orders/{order_id}/follow-up", summary="Run the targets answered since the last run")
def follow_up(order_id: str, body: StartBody) -> dict:
    return work_orders.follow_up(order_id, body.settings, body.shown())


# -- carrying a target out (the main process, with the run's token) ---------------------------------------
class LeaseBody(BaseModel):
    lease: int


class CloseOpBody(LeaseBody):
    outcome: Literal["applied", "already", "conflict", "failed"]
    note: str | None = Field(default=None, max_length=1000)


class SettleBody(LeaseBody):
    report: dict[str, Any]
    signals: dict[str, Any] | None = None


def _methods(task_id: str) -> list | None:
    return (briefing.for_task(task_id)["profile"]["body"] or {}).get("methods") or None


@router.post("/tasks/{task_id}/maintenance/begin", summary="Back the model up and write its operations down")
def begin(task_id: str, body: LeaseBody) -> dict:
    return maintenance.begin(task_id, body.lease)


@router.get("/tasks/{task_id}/maintenance/ops/{op_id}/state", summary="Whether the model holds the step's before")
def op_state(task_id: str, op_id: str, lease: int = Query(...)) -> dict:
    return maintenance.op_state(task_id, lease, op_id)


@router.post("/tasks/{task_id}/maintenance/ops/{op_id}/close", summary="An operation applied, already there, or not")
def close_op(task_id: str, op_id: str, body: CloseOpBody) -> dict:
    return maintenance.close_op(task_id, body.lease, op_id, body.outcome, body.note)


@router.post("/tasks/{task_id}/maintenance/settle", summary="End a deterministic target, inside the commit boundary")
def settle(task_id: str, body: SettleBody) -> dict:
    methods = _methods(task_id)
    with reservation.boundary():
        return maintenance.settle(task_id, body.lease, body.report, body.signals, methods)


@router.get("/tasks/{task_id}/work-order", summary="What an AI worker is told about the work order of its target")
def task_work_order(task_id: str) -> dict:
    return briefing.work_order_of(task_id) or {}


class RestoreBody(BaseModel):
    request_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,80}$")


class RestoredBody(BaseModel):
    op_id: str = Field(max_length=40)
    note: str | None = Field(default=None, max_length=1000)


@router.post("/backups/{backup_id}/restore-plan", summary="Write a restore down and back up what it replaces")
def restore_plan(backup_id: str, body: RestoreBody) -> dict:
    return maintenance.plan_restore(backup_id, body.request_id)


@router.post("/backups/{backup_id}/restored", summary="The core put the model back: the binding follows")
def restored(backup_id: str, body: RestoredBody) -> dict:
    from prism_lca.orchestration import backups

    return maintenance.restored(backup_id, body.op_id, _methods(backups.get(backup_id)["task_id"]))


@router.post("/backups/{backup_id}/restore-failed", summary="The core refused or failed the restore")
def restore_failed(backup_id: str, body: RestoredBody) -> dict:
    return maintenance.restore_failed(backup_id, body.op_id, body.note or "")
