"""Routes of the reference values (references.py, reference_check.py): a product's supplier value, a family's anchors
with the preview before one is set, the anchor tolerance, a family's literature range — what its research is told,
starting one, booking its requests and ending it — and, for the reviewer of a run's model, the range of its family
with the model's result measured against it.

Like every orchestration route they change nothing while a batch run holds the workspace (deps.py), except what the
run itself sends: its researches start, book and end through these routes."""
from __future__ import annotations

import json
import math
from typing import Annotated, Any

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    accepting,
    product_doubts,
    reference_check,
    references,
    review,
    scoring,
    store,
)
from prism_lca.orchestration.deps import DEPENDENCIES
from prism_lca.orchestration.portfolios import check_portfolio

router = APIRouter(prefix="/orchestration", tags=["orchestration"], dependencies=DEPENDENCIES)
PERSON = "you"
RUN = "run"


class SupplierBody(BaseModel):
    method: list[str] = Field(min_length=1, max_length=6)
    value: float
    unit: str = Field(min_length=1, max_length=60)
    per: str = Field(default=references.PIECE, min_length=1, max_length=40)
    tolerance: float = Field(default=references.SUPPLIER_TOLERANCE, gt=1, le=references.MAX_TOLERANCE)
    source: str = Field(min_length=1, max_length=references.MAX_TEXT)
    boundary: str = Field(default="", max_length=40)


class AnchorBody(BaseModel):
    #: A factor; None: the portfolio's default.
    tolerance: float | None = Field(default=None, gt=1, le=references.MAX_TOLERANCE)
    #: A model still waiting for review is accepted in the same step, with the usual check.
    accept: bool = False


class ToleranceBody(BaseModel):
    anchor_tolerance: float = Field(gt=1, le=references.MAX_TOLERANCE)


class StartBody(BaseModel):
    family: str = Field(min_length=1, max_length=400)
    #: The run the research belongs to (its costs go to that run's spend); None: started by a person.
    run_id: str | None = None


class BookBody(BaseModel):
    request_id: str = Field(default="", max_length=80)
    model: str = Field(default="", max_length=200)
    cost_usd: float = Field(default=0, ge=0)
    prompt: int = Field(default=0, ge=0)
    cached: int = Field(default=0, ge=0)
    completion: int = Field(default=0, ge=0)


class FinishBody(BaseModel):
    outcome: str
    studies: list[dict[str, Any]] = Field(default_factory=list, max_length=references.MAX_STUDIES)
    ranges: list[dict[str, Any]] = Field(default_factory=list, max_length=20)
    paragraph: str = Field(default="", max_length=references.MAX_TEXT)
    queries: list[str] = Field(default_factory=list, max_length=50)
    note: str = Field(default="", max_length=2000)
    model: str = Field(default="", max_length=200)
    #: What the research spent by its own count; what its bookings miss is added at its end.
    cost_usd: float = Field(default=0.0, ge=0, allow_inf_nan=False)


def _profile_body(conn, portfolio_id: str) -> dict:
    row = conn.execute("SELECT body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                       (portfolio_id,)).fetchone()
    return (json.loads(row["body"]) if row else None) or {}


# -- supplier values ---------------------------------------------------------------------------------------
@router.put("/products/{product_id}/supplier-value", summary="The value the customer delivered for the product")
def set_supplier(product_id: str, body: SupplierBody) -> dict:
    if not math.isfinite(body.value):
        raise PrismError("The supplier value is a number other than zero.", code="reference_invalid")
    return references.set_supplier(product_id, body.model_dump(), PERSON)


@router.delete("/products/{product_id}/supplier-value", summary="The product has no supplier value any more")
def clear_supplier(product_id: str) -> dict:
    return references.clear_supplier(product_id)


# -- the overview ------------------------------------------------------------------------------------------
@router.get("/portfolios/{portfolio_id}/references", summary="Each family's literature range, anchors and hints")
def overview(portfolio_id: str) -> dict:
    """What the portfolio's families have as reference values: the current literature range (with whether it fits
    the profile as it is now), the newest research when it is running or failed, the anchors (active or resting with
    the reason), and the hint for a family whose median lies outside its anchor band."""
    with store.reading() as conn:
        if conn is None:
            return {"families": {}, "anchors": [], "hints": {}, "settings": {}}
        check_portfolio(conn, portfolio_id)
        body = _profile_body(conn, portfolio_id)
        fit = references.fit_of(body)
        ev = review.evaluate(conn, portfolio_id)
        current = references.current_ranges(conn, portfolio_id)
        latest = references.latest_attempts(conn, portfolio_id)
        anchors = references.anchors(conn, portfolio_id)
    families: dict[str, dict] = {}
    for family in sorted(set(current) | set(latest)):
        row = current.get(family)
        last = latest.get(family)
        families[family] = {"current": row, "fits": bool(row and references.fits(row, fit)),
                            "latest": last if last and (not row or last["id"] != row["id"]) else None}
    return {"families": families, "anchors": anchors, "hints": ev["family_hints"],
            "anchor_tolerance": references.anchor_tolerance(ev["settings"]), "fit": fit}


@router.put("/portfolios/{portfolio_id}/anchor-tolerance", summary="How far a family may be from its anchor")
def set_anchor_tolerance(portfolio_id: str, body: ToleranceBody) -> dict:
    """The portfolio's default, a factor either way; an anchor may set its own. Shown, not built against: no model goes
    stale for it."""
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        return references.merge_review_settings(conn, portfolio_id, {"anchor_tolerance": body.anchor_tolerance})


# -- anchors -----------------------------------------------------------------------------------------------
def _portfolio_of(binding_id: str) -> str:
    with store.reading() as conn:
        row = conn.execute("SELECT p.portfolio_id FROM binding b JOIN product p ON p.id = b.product_id WHERE b.id = ?",
                           (binding_id,)).fetchone() if conn is not None else None
    if row is None:
        raise PrismError("No such model in this workspace's portfolios.", code="orchestration_not_found",
                         status_code=404)
    return row["portfolio_id"]


@router.get("/models/{binding_id}/anchor-preview", summary="What making the model its family's anchor would do")
def anchor_preview(binding_id: str, tolerance: float | None = Query(None, gt=1, le=references.MAX_TOLERANCE)) -> dict:
    """Before it is set, without any model: its distance to its family's median and how many of the family's models
    would then be off the anchor band."""
    portfolio_id = _portfolio_of(binding_id)
    with store.reading() as conn:
        ev = review.evaluate(conn, portfolio_id)
    return reference_check.preview(ev["entries"], ev["refs"], binding_id, tolerance, ev["settings"])


@router.put("/models/{binding_id}/anchor", summary="Make the model its family's anchor")
def set_anchor(binding_id: str, body: AnchorBody) -> dict:
    """An accepted model is made the anchor (again, on its current acceptance). One still waiting for review is
    accepted first when ``accept`` says so, with the usual check; refused, it is not made the anchor."""
    if body.accept:
        with store.reading() as conn:
            state = conn.execute("SELECT state FROM binding WHERE id = ?", (binding_id,)).fetchone()
        if state is not None and state["state"] == "needs_review":
            accepted = accepting.accept_checked(binding_id, PERSON)
            if not accepted.get("accepted"):
                return {"anchor": None, "accepted": accepted}
    return {"anchor": references.set_anchor(binding_id, body.tolerance, PERSON)}


@router.delete("/models/{binding_id}/anchor", summary="The model is its family's anchor no longer")
def clear_anchor(binding_id: str) -> dict:
    return references.clear_anchor(binding_id)


# -- literature ranges -------------------------------------------------------------------------------------
@router.get("/portfolios/{portfolio_id}/research-plan", summary="What a research of each family would be told")
def research_plan(portfolio_id: str, families: Annotated[list[str] | None, Query(max_length=500)] = None,
                  redo: bool = False) -> dict:
    """The families to research — those named, or every family without a range that fits the profile — each with
    exactly what the search would be told, or why it cannot be researched. Shown before anything is sent."""
    with store.reading() as conn:
        if conn is None:
            return {"families": []}
        check_portfolio(conn, portfolio_id)
        body = _profile_body(conn, portfolio_id)
        return {"families": references.research_families(conn, portfolio_id, body, families, redo),
                "fit": references.fit_of(body), "research_cap_usd": references.RESEARCH_CAP_USD}


@router.post("/portfolios/{portfolio_id}/research", summary="A research of a family begins")
def start_research(portfolio_id: str, body: StartBody) -> dict:
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found",
                             status_code=404)
        check_portfolio(conn, portfolio_id)
        if body.run_id:
            run = conn.execute("SELECT profile_revision_id FROM run WHERE id = ? AND portfolio_id = ?",
                               (body.run_id, portfolio_id)).fetchone()
            if run is None:
                raise PrismError("No such run of this portfolio.", code="orchestration_not_found", status_code=404)
            profile = conn.execute("SELECT body FROM profile_revision WHERE id = ?",
                                   (run["profile_revision_id"],)).fetchone()
            profile_body = json.loads(profile["body"]) if profile else {}
        else:
            profile_body = _profile_body(conn, portfolio_id)
    return references.start_research(portfolio_id, body.family, profile_body, body.run_id, RUN if body.run_id
                                     else PERSON)


@router.post("/research/{research_id}/ledger", summary="Book one provider request of a research")
def book_research(research_id: str, body: BookBody) -> dict:
    return references.book(research_id, body.model_dump())


@router.post("/research/{research_id}/finish", summary="What a research came to")
def finish_research(research_id: str, body: FinishBody) -> dict:
    return references.finish_research(research_id, body.model_dump())


# -- for the reviewer of a run's model -----------------------------------------------------------------------
@router.get("/tasks/{task_id}/reference-range", summary="The family's literature range, the model measured against it")
def task_reference_range(task_id: str, method: str = Query(..., max_length=2000),
                         score: float | None = None, amount: float | None = None,
                         unit: str = Query("", max_length=60), result_unit: str = Query("", max_length=60)) -> dict:
    """For the reviewer of the task's model, never for its worker: the range of the product's family that fits the
    profile the task's run was planned with, and the model's result (``score`` in ``method`` for ``amount`` ``unit``
    of its reference product) per the range's basis, with how far outside it lies. ``range`` is None when the family
    has none that fits, or the result is in another indicator."""
    try:
        method_parts = json.loads(method)
    except json.JSONDecodeError:
        method_parts = None
    if not isinstance(method_parts, list) or not method_parts:
        raise PrismError("method is the indicator as a JSON list of its name parts.", code="reference_invalid")
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found",
                             status_code=404)
        task = conn.execute(
            "SELECT t.product_id, t.family_key, t.product_revision_id, r.portfolio_id, pr.body FROM task t "
            "JOIN run r ON r.id = t.run_id JOIN profile_revision pr ON pr.id = r.profile_revision_id WHERE t.id = ?",
            (task_id,)).fetchone()
        if task is None:
            raise PrismError("No such task.", code="orchestration_not_found", status_code=404)
        family = task["family_key"] or (conn.execute("SELECT family_key FROM product WHERE id = ?",
                                                     (task["product_id"],)).fetchone() or {"family_key": None})[
            "family_key"]
        fit = references.fit_of(json.loads(task["body"]) or {})
        row = references.range_for(conn, task["portfolio_id"], family, fit)
        revision = conn.execute("SELECT normalized FROM product_revision WHERE id = ?",
                                (task["product_revision_id"],)).fetchone()
        fields = json.loads(revision["normalized"]) if revision else {}
        usable, delivered, _why = product_doubts.Doubts(conn, task["portfolio_id"], {task["product_id"]}).usable(
            task["product_id"], fields)
        quantity = product_doubts.basis_quantity(usable, delivered)
    if row is None or fit["method"] != references.method_text(method_parts):
        return {"range": None, "family": family}
    per, basis = scoring.per_quantity(score, quantity, {"amount": amount, "unit": unit}) if score is not None \
        else (None, None)
    rng = next((r for r in row["ranges"] if basis and scoring.basis_key(r["basis"]) == scoring.basis_key(basis)),
               None)
    out: dict[str, Any] = {"family": family, "research_id": row["id"], "ranges": row["ranges"],
                           "paragraph": row["paragraph"], "studies": [s for s in row["studies"] if s.get("counted")],
                           "range": rng, "built": per, "basis": basis, "factor": None, "other_sign": False}
    if rng is not None and per is not None:
        factor = reference_check.unit_factor(result_unit, rng["unit"]) if rng.get("unit") and result_unit else 1.0
        if factor is not None:
            out["built"] = per * factor
            out["factor"], out["other_sign"] = scoring.distance_open(per * factor, rng.get("low"), rng.get("high"))
            out["above"] = reference_check.is_above(per * factor, rng.get("low"), rng.get("high"))
    return out
