"""``/api/v1/orchestration`` routes of the pre-check before a knowledge re-check starts (knowledge_precheck.py): which
targets it would ask about, a target's dossier, the verdicts, and the journal of its requests, which the main process
calls (precheck.ts), and leaving targets out, which the window does. It reads the verdicts with the work order."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from prism_lca.orchestration import knowledge_precheck, work_orders
from prism_lca.orchestration.deps import DEPENDENCIES

router = APIRouter(prefix="/orchestration", tags=["orchestration"], dependencies=DEPENDENCIES)


@router.get("/work-orders/{order_id}/precheck", summary="The targets a pre-check would ask about")
def waiting(order_id: str) -> dict:
    return knowledge_precheck.waiting(order_id)


# A GET: it reads the model and brings the model index up to date, a cache.
@router.get("/work-orders/{order_id}/precheck/{product_id}", summary="A target's product, model and open entries")
def dossier(order_id: str, product_id: str) -> dict:
    return knowledge_precheck.dossier(order_id, product_id)


class RequestBody(BaseModel):
    request_id: str | None = Field(default=None, max_length=200)
    model: str = Field(default="", max_length=200)
    cost_usd: float | None = None
    prompt: int | None = None
    cached: int | None = None
    completion: int | None = None


# This and "leave-out" before the route with a product id, which would take them for one.
@router.post("/work-orders/{order_id}/precheck/book", summary="Book one provider request of the pre-check")
def book(order_id: str, body: RequestBody) -> dict:
    return knowledge_precheck.book(order_id, body.model_dump())


class LeaveOutBody(BaseModel):
    out: bool = Field(description="True: leave out; False: take that back")
    product_id: str | None = Field(default=None, max_length=200, description="One target; without it, all of them")


@router.post("/work-orders/{order_id}/precheck/leave-out", summary="Leave the targets with nothing to change out")
def leave_out(order_id: str, body: LeaveOutBody) -> dict:
    knowledge_precheck.leave_out(order_id, body.out, body.product_id)
    return work_orders.get(order_id)


class VerdictsBody(BaseModel):
    #: The state the dossier showed, as it came with it.
    fingerprint: str = Field(max_length=200)
    revision: str = Field(max_length=200)
    family: str | None = Field(default=None, max_length=1000)
    model: str = Field(max_length=200)
    cut: bool
    answers: list[dict[str, Any]] = Field(max_length=500)


@router.post("/work-orders/{order_id}/precheck/{product_id}", summary="Keep the verdicts for a target")
def save(order_id: str, product_id: str, body: VerdictsBody) -> dict:
    return knowledge_precheck.save(order_id, product_id, body.model_dump(include={"fingerprint", "revision", "family"}),
                                   body.answers, model=body.model, cut=body.cut)
