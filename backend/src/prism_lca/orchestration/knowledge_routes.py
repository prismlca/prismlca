"""``/api/v1/orchestration`` routes that keep a batch consistent across its products: the knowledge base
(knowledge.py; a person's writes here, a worker's through its attempt, worker_knowledge.py), claims, the
pilot wave and its release (pilots.py, pilot_release.py), and precedents (precedents.py).

What the knowledge base refuses is answered, not raised — ``{refused, code, entries}`` — for a person as for
a worker: both read the sentence and the entries it names. While a batch run holds the workspace, a person's
write is refused like every other change of the orchestration data (deps.py).
"""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from prism_lca.orchestration import (
    copied_texts,
    entry_objections,
    knowledge,
    knowledge_conflicts,
    knowledge_families,
    pilot_release,
    pilots,
    precedents,
    store,
    worker_knowledge,
)
from prism_lca.orchestration.deps import DEPENDENCIES
from prism_lca.orchestration.pilot_choice import MAX_PILOTS
from prism_lca.orchestration.portfolios import check_portfolio

router = APIRouter(prefix="/orchestration", tags=["orchestration"], dependencies=DEPENDENCIES)

PERSON = {"kind": "person", "role": "person", "label": "you"}


class WriteBody(BaseModel):
    entry: dict[str, Any]
    distinct_from: list[str] = Field(default_factory=list, max_length=knowledge.MAX_DISTINCT)


class ShownEntry(BaseModel):
    id: str = Field(max_length=40)
    version: int


class Shown(BaseModel):
    #: The entries the worker's attempt has read, each at the version it read, as its tool counted what reached
    #: the model. Required: a worker writes nothing past an entry of its scope it has not read.
    shown: list[ShownEntry] = Field(max_length=5000)
    #: How many characters of entries one refusal can bring the worker's model whole.
    room: int = Field(default=knowledge.UNREAD_CHARS, ge=1000, le=200_000)

    def read(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for e in self.shown:
            out[e.id] = max(e.version, out.get(e.id, 0))
        return out


class WorkerWriteBody(WriteBody, Shown):
    pass


class ReplaceBody(BaseModel):
    version: int
    entry: dict[str, Any]
    reason: str = Field(default="", max_length=2000)


class WorkerReplaceBody(ReplaceBody, Shown):
    #: In a work order: what shows the entry wrong for products the order does not cover (order_knowledge.py).
    beyond_order: str = Field(default="", max_length=2000)


class WithdrawBody(BaseModel):
    version: int
    reason: str = Field(default="", max_length=2000)


class ApplyBody(BaseModel):
    version: int
    how: str = Field(default="", max_length=500)


class ClaimBody(BaseModel):
    topic: str = Field(min_length=1, max_length=200)
    scope: dict[str, Any] | None = None


class SeenBody(BaseModel):
    ids: list[str] | None = Field(default=None, max_length=500)  # none: every entry not seen yet


class SettleBody(BaseModel):
    entry: str = Field(max_length=100)
    other: str = Field(max_length=100)
    note: str = Field(max_length=knowledge_conflicts.MAX_NOTE)


class PilotChoice(BaseModel):
    """The pilots a person chose for a family, in the order they are built (pilot_choice.py)."""
    family: str = Field(min_length=1, max_length=200)
    product_ids: list[str] = Field(min_length=1, max_length=MAX_PILOTS)


class PlanBody(BaseModel):
    product_ids: list[str] = Field(min_length=1, max_length=5000)
    pilots: list[PilotChoice] = Field(default_factory=list, max_length=5000)


class RevisePilot(BaseModel):
    task_id: str = Field(max_length=100)
    note: str = Field(default="", max_length=2000)


class ReleaseDecision(BaseModel):
    family: str | None = Field(default=None, max_length=200)
    # Neither release nor revise: released.
    release: bool | None = None
    revise: list[RevisePilot] | None = Field(default=None, max_length=3)
    playbook: str = Field(default="", max_length=2000)


class ReleaseBody(BaseModel):
    # Each family decided now, up to as many as a run has products; left out: every family that waits is released.
    decisions: list[ReleaseDecision] | None = Field(default=None, max_length=5000)


class DiscardCopyBody(BaseModel):
    attempt_id: str
    reason: str = Field(max_length=4000)
    # Only whether it may: the main process asks before it empties the model, and records after.
    check: bool = False


class InheritBody(BaseModel):
    lease: int
    # The copy map of the core's duplicate: original code -> the copy's, for processes and exchanges.
    mapping: dict[str, dict[str, str]] = Field(default_factory=dict)
    # The markers that stand in the copy: an assumption of the original whose block is gone is not inherited.
    markers: list[str] | None = Field(default=None, max_length=5000)


def _refused(r: knowledge.Refusal) -> dict:
    return {"refused": r.message, "code": r.code, "entries": r.entries}


# -- a person's knowledge base ----------------------------------------------------------------------------
@router.get("/portfolios/{portfolio_id}/knowledge", summary="The portfolio's knowledge entries")
def list_knowledge(portfolio_id: str, query: str | None = Query(default=None, max_length=300),
                   group: str | None = Query(default=None, pattern="^unseen$"),
                   offset: int = Query(0, ge=0), limit: int = Query(knowledge.LIST_PAGE, ge=1, le=500)) -> dict:
    return knowledge.listing(portfolio_id, query, group, offset=offset, limit=limit)


@router.post("/portfolios/{portfolio_id}/knowledge", summary="Write a knowledge entry by hand")
def write_knowledge(portfolio_id: str, body: WriteBody) -> dict:
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        try:
            entry = knowledge.write(conn, portfolio_id, body.entry, PERSON, default_family=None,
                                    distinct_from=body.distinct_from)
        except knowledge.Refusal as r:
            return _refused(r)
    return {"entry": entry}


@router.get("/knowledge/{kid}", summary="A knowledge entry with its history and the models that used it")
def knowledge_detail(kid: str) -> dict:
    return knowledge.detail(kid)


@router.post("/knowledge/{kid}/replace", summary="Correct a knowledge entry (names the models it leaves behind)")
def replace_knowledge(kid: str, body: ReplaceBody) -> dict:
    with store.writing() as conn:
        try:
            return knowledge.replace(conn, kid, body.version, body.entry, body.reason, PERSON)
        except knowledge.Refusal as r:
            return _refused(r)


@router.post("/knowledge/{kid}/withdraw", summary="Withdraw a knowledge entry (names the models that used it)")
def withdraw_knowledge(kid: str, body: WithdrawBody) -> dict:
    with store.writing() as conn:
        try:
            return knowledge.withdraw(conn, kid, body.version, body.reason, PERSON)
        except knowledge.Refusal as r:
            return _refused(r)


class SortingCost(BaseModel):
    run_id: str | None = Field(default=None, max_length=80)
    request_id: str | None = Field(default=None, max_length=200)
    model: str | None = Field(default=None, max_length=200)
    cost_usd: float | None = None
    prompt: int | None = None
    cached: int | None = None
    completion: int | None = None


class FamiliesBody(BaseModel):
    version: int = Field(ge=1)
    families: list[str] = Field(min_length=1, max_length=5000)
    concerns: bool


@router.post("/knowledge/{kid}/families", summary="Say whether an entry concerns these families")
def decide_families(kid: str, body: FamiliesBody) -> dict:
    return knowledge_families.decide(kid, body.version, body.families, body.concerns)


@router.get("/portfolios/{portfolio_id}/knowledge-sorting", summary="The entries whose families are still to be sorted")
def sorting_pending(portfolio_id: str) -> dict:
    return knowledge_families.pending(portfolio_id)


class SortingAnswer(BaseModel):
    id: str = Field(max_length=40)
    version: int = Field(ge=1)
    asked: list[str] = Field(max_length=5000)
    every: bool = False
    concerns: list[str] = Field(default_factory=list, max_length=5000)
    # "not" is a word of the language.
    excluded: list[str] = Field(default_factory=list, max_length=5000)
    reason: str = Field(default="", max_length=2000)


class SortingBody(BaseModel):
    model: str = Field(max_length=200)
    #: What each family was when the question was put; an answer about one that changed since is not taken.
    states: dict[str, str]
    answers: list[SortingAnswer] = Field(max_length=500)


@router.post("/portfolios/{portfolio_id}/knowledge-sorting", summary="Record which families entries concern")
def sorting_record(portfolio_id: str, body: SortingBody) -> dict:
    return knowledge_families.record(portfolio_id, body.model, body.states, [a.model_dump() for a in body.answers])


@router.get("/portfolios/{portfolio_id}/knowledge-sorting/kept-back",
            summary="The entries finished models are not checked against, sorted out for their family")
def sorting_kept_back(portfolio_id: str) -> dict:
    return {"entries": knowledge_families.kept_back(portfolio_id)}


@router.post("/portfolios/{portfolio_id}/knowledge-sorting/ledger", summary="Book one request that sorted entries")
def sorting_book(portfolio_id: str, body: SortingCost) -> dict:
    return knowledge_families.book(portfolio_id, body.run_id, body.model_dump())


@router.post("/portfolios/{portfolio_id}/knowledge/seen", summary="Mark workers' entries as read by a person")
def knowledge_seen(portfolio_id: str, body: SeenBody) -> dict:
    return knowledge.mark_seen(portfolio_id, body.ids)


@router.get("/portfolios/{portfolio_id}/knowledge-conflicts", summary="Contradictions the models' re-checks named")
def list_conflicts(portfolio_id: str) -> dict:
    return knowledge_conflicts.listing(portfolio_id)


@router.post("/portfolios/{portfolio_id}/knowledge-conflicts/settle", summary="Both hold: say how they go together")
def settle_conflict(portfolio_id: str, body: SettleBody) -> dict:
    return knowledge_conflicts.settle(portfolio_id, body.entry, body.other, body.note)


# -- a worker's knowledge base and claims -----------------------------------------------------------------
@router.post("/attempts/{attempt_id}/knowledge", summary="The worker writes a knowledge entry")
def worker_write(attempt_id: str, body: WorkerWriteBody) -> dict:
    return worker_knowledge.write(attempt_id, body.entry, body.distinct_from, body.read(), body.room)


@router.post("/attempts/{attempt_id}/knowledge/{kid}/replace", summary="The worker corrects a knowledge entry")
def worker_replace(attempt_id: str, kid: str, body: WorkerReplaceBody) -> dict:
    return worker_knowledge.replace(attempt_id, kid, body.version, body.entry, body.reason, body.read(), body.room,
                                    body.beyond_order)


@router.post("/attempts/{attempt_id}/knowledge/{kid}/apply", summary="The worker's model uses this entry")
def worker_apply(attempt_id: str, kid: str, body: ApplyBody) -> dict:
    return worker_knowledge.apply(attempt_id, kid, body.version, body.how or "applied")


@router.post("/attempts/{attempt_id}/claims", summary="The worker claims a question the family will need")
def worker_claim(attempt_id: str, body: ClaimBody) -> dict:
    return worker_knowledge.claim(attempt_id, body.topic, body.scope)


# -- the pilot wave ---------------------------------------------------------------------------------------
@router.post("/portfolios/{portfolio_id}/runs/plan", summary="Which products a run would build first as pilots")
def plan_run(portfolio_id: str, body: PlanBody) -> dict:
    return pilots.preview(portfolio_id, body.product_ids, None, [c.model_dump() for c in body.pilots])


@router.get("/runs/{run_id}/pilots", summary="The run's pilots per family, for their release")
def run_pilots(run_id: str) -> dict:
    return pilots.summary(run_id)


@router.post("/runs/{run_id}/release", summary="Release the families whose pilots a person has seen")
def release_pilots(run_id: str, body: ReleaseBody) -> dict:
    decisions = None if body.decisions is None else [d.model_dump() for d in body.decisions]
    return pilot_release.release(run_id, decisions)


# -- precedents -------------------------------------------------------------------------------------------
@router.post("/tasks/{task_id}/start", summary="How the task's model starts (decided once, then kept)")
def task_start(request: Request, task_id: str) -> dict:
    repo = request.app.state.repository

    def made(birth: str) -> bool:
        name = repo.database_born(birth)
        return bool(name) and not repo.database_pending(name)

    return precedents.start_of(task_id, made)


@router.post("/tasks/{task_id}/inherit", summary="Record what the task's copied model came with")
def task_inherit(task_id: str, body: InheritBody) -> dict:
    return precedents.inherit(task_id, body.lease, body.mapping, body.markers)


@router.post("/tasks/{task_id}/discard-copy", summary="Record that the task's copied model is discarded, to build anew")
def task_discard_copy(task_id: str, body: DiscardCopyBody) -> dict:
    return precedents.discard_copy(task_id, body.attempt_id, body.reason, body.check)


@router.get("/tasks/{task_id}/written-knowledge", summary="The entries in force that the task's own worker wrote")
def task_written_knowledge(task_id: str) -> dict:
    with store.reading() as conn:
        if conn is None:
            return {"entries": []}
        # With what an earlier attempt's review said against them: the next attempt takes that up.
        return {"entries": entry_objections.attach_for_task(conn, task_id, knowledge.written_by(conn, task_id))}


class EntryObjection(BaseModel):
    """What the pilot's reviewer said against an entry the pilot wrote (entry_objections.py)."""

    id: str = Field(max_length=40)
    version: int = Field(ge=1)
    setting: str = Field(max_length=200)
    words: str = Field(max_length=2000)
    #: The pilot's reason for leaving the entry as it is; empty when it corrected it, or gave none.
    reason: str = Field(default="", max_length=1000)


class ObjectionsBody(BaseModel):
    objections: list[EntryObjection] = Field(max_length=100)


@router.post("/attempts/{attempt_id}/entry-objections", summary="What the attempt's reviews said against its entries")
def record_entry_objections(attempt_id: str, body: ObjectionsBody) -> dict:
    return entry_objections.record(attempt_id, [o.model_dump() for o in body.objections])


@router.get("/tasks/{task_id}/copied-texts", summary="What a copied model still says word for word as its original")
def task_copied_texts(task_id: str) -> dict:
    return copied_texts.of_task(task_id)


@router.get("/tasks/{task_id}/precedents", summary="Released models of the product's family, with their records")
def task_precedents(task_id: str, query: str | None = Query(default=None, max_length=300)) -> dict:
    return {"precedents": precedents.for_tool(task_id, query)}
