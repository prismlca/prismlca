"""Routes of the review: the queue and each product's priority, accepting models, giving outdated ones back to review
without a run (returning.py), where one model stands (for the canvas), answering grouped decisions, canary references,
and the portfolio's results with their export. Like every orchestration route they change nothing while a batch run
holds the workspace (deps.py): a person pauses the run to accept or answer."""
from __future__ import annotations

import json
import math
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from prism_lca import _log
from prism_lca.engine import model_fingerprint, reservation
from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    accepting,
    bindings,
    briefing,
    decisions,
    results,
    results_export,
    returning,
    review,
    store,
)
from prism_lca.orchestration.deps import DEPENDENCIES
from prism_lca.orchestration.portfolios import check_portfolio

router = APIRouter(prefix="/orchestration", tags=["orchestration"], dependencies=DEPENDENCIES)
PERSON = "you"


class AcceptBody(BaseModel):
    binding_ids: list[str] = Field(min_length=1, max_length=accepting.MAX_AT_ONCE)
    #: "Accept all green": each is checked to be green still, and the acceptance is recorded as that action.
    only_green: bool = False


class BackBody(BaseModel):
    #: The outdated models to give back; none named: every outdated model of the portfolio.
    binding_ids: list[str] | None = Field(default=None, max_length=returning.MAX_AT_ONCE)


class LeaseBody(BaseModel):
    lease: int


class SettleBody(LeaseBody):
    report: dict[str, Any]
    signals: dict[str, Any] | None = None


class AnswerBody(BaseModel):
    answer: str = Field(min_length=1, max_length=decisions.MAX_ANSWER)
    save_as_knowledge: bool = False


class ThresholdsBody(BaseModel):
    red: int = Field(gt=1, le=100)
    yellow: int = Field(gt=0, lt=100)


class CanaryBody(BaseModel):
    method: list[str] = Field(min_length=1, max_length=6)
    value: float
    unit: str = Field(default="", max_length=60)
    tolerance: float = Field(gt=0, le=5)          # a share: 0.5 = ±50 %
    source: str = Field(min_length=1, max_length=500)


@router.get("/portfolios/{portfolio_id}/review", summary="The review queue of the portfolio")
def review_queue(portfolio_id: str,
                 group: Literal["back", "red", "odd", "canaries", "sample", "yellow", "deferred", "stale"] | None = None,
                 offset: int = Query(0, ge=0), limit: int = Query(review.GROUP_PAGE, ge=0, le=200)) -> dict:
    """Each group's first ``limit`` items with complete counts (``limit=0``: the counts alone, for a tab's
    badge); ``group`` + ``offset`` page through one group. Each outdated model shown says what keeps it from going
    back to review without a run: ``needs_run`` (what only a new run answers, empty when nothing does) and
    ``held_by_run`` (a run that has not ended holds it)."""
    out = review.queue(portfolio_id, group=group, offset=offset, limit=limit)
    stale = out["groups"].get("stale") or []
    keeps = returning.keeps(portfolio_id, [e["binding_id"] for e in stale if e.get("binding_id")])
    for e in stale:
        k = keeps.get(e.get("binding_id")) or {}
        e["needs_run"], e["held_by_run"] = k.get("needs_run", []), bool(k.get("held"))
    return out


@router.get("/portfolios/{portfolio_id}/scores", summary="Each product's review priority and light")
def product_scores(portfolio_id: str, ids: Annotated[list[str] | None, Query(max_length=500)] = None) -> dict:
    """Every product's, or with ``ids`` (repeated) only those — the page a table shows."""
    return review.scores(portfolio_id, ids)


@router.put("/portfolios/{portfolio_id}/review-settings", summary="The review thresholds of the portfolio")
def set_thresholds(portfolio_id: str, body: ThresholdsBody) -> dict:
    """Where yellow and red start. Shown, not built against: no model goes stale for it."""
    if body.yellow >= body.red:
        raise PrismError("Yellow starts below red.", code="review_invalid")
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        settings = {"thresholds": {"red": body.red, "yellow": body.yellow}}
        conn.execute("UPDATE portfolio SET review_settings = ? WHERE id = ?", (json.dumps(settings), portfolio_id))
    return settings


@router.post("/portfolios/{portfolio_id}/accept", summary="Accept models that still are what was published")
def accept(portfolio_id: str, body: AcceptBody) -> dict:
    ids = list(dict.fromkeys(body.binding_ids))
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found",
                             status_code=404)
        check_portfolio(conn, portfolio_id)
        mine = {r["id"] for r in conn.execute(
            f"SELECT b.id FROM binding b JOIN product p ON p.id = b.product_id WHERE p.portfolio_id = ? AND b.id IN "
            f"({','.join('?' * len(ids))})", (portfolio_id, *ids))}
        green, back = None, set()
        if body.only_green:
            ev = review.evaluate(conn, portfolio_id)
            published = [e for e in ev["entries"] if e["kind"] == "published"]
            # A model no run built is accepted with a look at it, never along with the green ones.
            back = {e.get("binding_id") for e in published if e.get("after_build")}
            green = {e.get("binding_id") for e in published if e.get("light") == "green"} - back
    out = []
    by = f"{PERSON} (accept all green)" if body.only_green else PERSON
    for bid in ids:
        if bid not in mine:
            out.append({"binding_id": bid, "accepted": False, "why": "Not a model of this portfolio."})
            continue
        if green is not None and bid not in green:
            why = ("It went back to review without a run: accept it on its own or with a selection."
                   if bid in back else "No longer green.")
            out.append({"binding_id": bid, "accepted": False, "why": why})
            continue
        t = accepting.target(bid)
        if t["state"] != "needs_review":
            out.append(accepting.accept_one(bid, None, by))  # refuses with what it is
            continue
        # Fingerprint and record with nothing able to change the workspace in between; one model at a time, so
        # a long list never holds calculations up for long.
        with reservation.still():
            try:
                fingerprint = model_fingerprint.compute(t["database"], t["methods"])
            except Exception as exc:  # noqa: BLE001 - a model that cannot be read is not accepted, said so
                _log.swallowed(exc, "review_routes.accept fingerprint")
                fingerprint = None
            out.append(accepting.accept_one(bid, fingerprint, by))
    return {"results": out, "accepted": sum(1 for r in out if r.get("accepted"))}


@router.get("/model", summary="Where a model stands in the portfolio a run built it for")
def model_standing(
    database: str | None = Query(None, min_length=1, max_length=400),
    uid: str | None = Query(None, min_length=1, max_length=200),
) -> dict:
    """What the canvas tells a person, and an agent, before they change a model: one waiting for review or accepted
    goes stale with the first change (bindings.py ``edited``). It is asked about a model by its exact name — a caller
    holding another spelling resolves it against the database list first, as the package may not reach the module
    that resolves names for writes — or about ``uid``, an input a tag selection names on its own, whose model a write
    finds by searching them all. ``database`` in the answer is that model, None when there is none; ``model`` is None
    for a model no run built."""
    if (database is None) == (uid is None):
        raise PrismError("Name the model (database) or one of its inputs (uid), not both.",
                         code="standing_target", status_code=422)
    name = _reached(database, uid)
    return {"database": name, "model": bindings.of_model(name) if name else None}


def _reached(database: str | None, uid: str | None) -> str | None:
    """The model asked about, or the one holding the input; an unknown input, or one two models hold, reaches none."""
    from prism_lca.engine.tag_scope import find_input

    if uid is None:
        return database
    try:
        consumer, _ex = find_input(uid)
    except PrismError:
        return None
    return consumer.key[0]


# A GET: it writes nothing, so a person can see it while a run holds the workspace.
@router.get("/portfolios/{portfolio_id}/back-to-review", summary="How many outdated models would go back to review "
            "without a run, and why the others would not")
def back_preview(portfolio_id: str,
                 ids: Annotated[list[str] | None, Query(max_length=returning.MAX_AT_ONCE)] = None) -> dict:
    """Every outdated model of the portfolio, or with ``ids`` (repeated) only those."""
    return returning.preview(portfolio_id, ids)


@router.post("/portfolios/{portfolio_id}/back-to-review", summary="A run without AI that gives outdated models back")
def back_to_review(portfolio_id: str, body: BackBody) -> dict:
    """Creates the run; the main process starts it like any other."""
    return returning.start(portfolio_id, body.binding_ids)


@router.post("/tasks/{task_id}/back-to-review/begin", summary="Whether the task's model still goes back")
def back_begin(task_id: str, body: LeaseBody) -> dict:
    return returning.begin(task_id, body.lease)


@router.post("/tasks/{task_id}/back-to-review/settle", summary="The model back in review, inside the commit boundary")
def back_settle(task_id: str, body: SettleBody) -> dict:
    methods = briefing.methods_of_task(task_id) or None
    with reservation.boundary():
        return returning.settle(task_id, body.lease, body.report, body.signals, methods)


@router.post("/portfolios/{portfolio_id}/decisions/{group_id}/answer",
             summary="Answer a decision need for every product of its group")
def answer(portfolio_id: str, group_id: str, body: AnswerBody) -> dict:
    return decisions.answer(portfolio_id, group_id, body.answer, PERSON, body.save_as_knowledge)


@router.put("/products/{product_id}/canary", summary="Make the product a canary with a known reference result")
def set_canary(product_id: str, body: CanaryBody) -> dict:
    if not math.isfinite(body.value) or body.value == 0:
        raise PrismError("The reference value is a number other than zero.", code="canary_invalid")
    return _write_canary(product_id, {
        "method": body.method, "value": body.value, "unit": body.unit.strip(), "tolerance": body.tolerance,
        "source": body.source.strip(),
    })


@router.delete("/products/{product_id}/canary", summary="The product is no canary any more")
def clear_canary(product_id: str) -> dict:
    return _write_canary(product_id, None)


def _write_canary(product_id: str, canary: dict[str, Any] | None) -> dict:
    with store.writing() as conn:
        row = conn.execute("SELECT id FROM product WHERE id = ?", (product_id,)).fetchone()
        if row is None:
            raise PrismError("No product with this id in this workspace.", code="orchestration_not_found",
                             status_code=404)
        value = json.dumps(canary | {"set_at": now_iso(), "set_by": PERSON}, ensure_ascii=False) if canary else None
        conn.execute("UPDATE product SET canary = ? WHERE id = ?", (value, product_id))
    return {"product_id": product_id, "canary": json.loads(value) if value else None}


@router.get("/portfolios/{portfolio_id}/results", summary="A page of products × indicators, and the spread per family")
def results_table(
    portfolio_id: str,
    q: str | None = Query(default=None, max_length=200),
    family: str | None = Query(default=None, max_length=200),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=results.MAX_PAGE),
) -> dict:
    """``family=`` (empty) lists the products without a family."""
    return results.table(portfolio_id, q=q, family=family, offset=offset, limit=limit)


# A GET: exporting writes nothing here, so it works while a run holds the workspace.
@router.get("/portfolios/{portfolio_id}/results/export", summary="The results as XLSX or CSV (base64)")
def export_results(portfolio_id: str, format: Literal["xlsx", "csv"] = "xlsx",  # noqa: A002 - query name
                   layout: Literal["long", "wide"] = "long") -> dict:
    return results_export.export_file(portfolio_id, format, layout)
