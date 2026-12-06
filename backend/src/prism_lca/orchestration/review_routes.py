"""Routes of the review: the queue and each product's priority, accepting models, answering grouped decisions,
canary references, and the portfolio's results with their export. Like every orchestration route they change
nothing while a batch run holds the workspace (deps.py): a person pauses the run to accept or answer."""
from __future__ import annotations

import json
import math
from typing import Any, Literal

from fastapi import APIRouter
from pydantic import BaseModel, Field

from prism_lca import _log
from prism_lca.engine import model_fingerprint, reservation
from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import accepting, decisions, results, review, store
from prism_lca.orchestration.deps import DEPENDENCIES
from prism_lca.orchestration.portfolios import check_portfolio

router = APIRouter(prefix="/orchestration", tags=["orchestration"], dependencies=DEPENDENCIES)
PERSON = "you"


class AcceptBody(BaseModel):
    binding_ids: list[str] = Field(min_length=1, max_length=accepting.MAX_AT_ONCE)
    #: "Accept all green": each is checked to be green still, and the acceptance is recorded as that action.
    only_green: bool = False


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
def review_queue(portfolio_id: str) -> dict:
    return review.queue(portfolio_id)


@router.get("/portfolios/{portfolio_id}/scores", summary="Each product's review priority and light")
def product_scores(portfolio_id: str) -> dict:
    return review.scores(portfolio_id)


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
        green = None
        if body.only_green:
            ev = review.evaluate(conn, portfolio_id)
            green = {e.get("binding_id") for e in ev["entries"] if e["kind"] == "published" and e.get("light") == "green"}
    out = []
    by = f"{PERSON} (accept all green)" if body.only_green else PERSON
    for bid in ids:
        if bid not in mine:
            out.append({"binding_id": bid, "accepted": False, "why": "Not a model of this portfolio."})
            continue
        if green is not None and bid not in green:
            out.append({"binding_id": bid, "accepted": False, "why": "No longer green."})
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


@router.get("/portfolios/{portfolio_id}/results", summary="Products × indicators, and the spread per family")
def results_table(portfolio_id: str) -> dict:
    return results.table(portfolio_id)


# A GET: exporting writes nothing here, so it works while a run holds the workspace.
@router.get("/portfolios/{portfolio_id}/results/export", summary="The results as XLSX or CSV (base64)")
def results_export(portfolio_id: str, format: Literal["xlsx", "csv"] = "xlsx") -> dict:  # noqa: A002 - query name
    with store.reading() as conn:
        name = check_portfolio(conn, portfolio_id)["name"] if conn is not None else ""
    return results.export_file(portfolio_id, format, name)
