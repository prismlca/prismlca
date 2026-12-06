"""The workspace reservation of a batch run (engine/reservation.py): take it, give it back, see who holds it.

Sync routes: taking it waits for the writes in flight under the LCA and project locks, which must never
block the event loop.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from prism_lca.api.v1.deps import require_token
from prism_lca.engine import reservation

router = APIRouter(prefix="/reservation", tags=["reservation"], dependencies=[Depends(require_token)])


class AcquireRequest(BaseModel):
    label: str = Field(min_length=1, max_length=200)


class TokenRequest(BaseModel):
    token: str = Field(min_length=1, max_length=200)


class OwnChatRequest(TokenRequest):
    chat_id: str = Field(min_length=1, max_length=200)


@router.get("", summary="Who holds the workspace now, if anyone (never the token)")
def get_status() -> dict:
    return {"reservation": reservation.status()}


@router.post("/acquire", summary="Reserve the active workspace for a batch run")
def acquire(body: AcquireRequest) -> dict:
    return reservation.acquire(body.label)


@router.post("/release", summary="Give the workspace back")
def release(body: TokenRequest) -> dict:
    return {"released": reservation.release(body.token)}


@router.post("/chats", summary="Mark a chat as the run's, so it is not deleted while the run works in it")
def own_chat(body: OwnChatRequest) -> dict:
    return {"ok": reservation.own_chat(body.token, body.chat_id)}


class HandOverRequest(TokenRequest):
    database: str = Field(min_length=1, max_length=200)
    chat_id: str | None = Field(default=None, max_length=200)


@router.post("/hand-over", summary="Give one model to the person while the run goes on in the others")
def hand_over(body: HandOverRequest) -> dict:
    return {"ok": reservation.hand_over(body.token, body.database, body.chat_id)}
