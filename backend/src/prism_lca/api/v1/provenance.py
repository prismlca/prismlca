"""Provenance logs: what the model build researched, and what its internal review found.

Both are logs, not model state — appended by the AI tools as a side effect of doing the work, read
by the report (bibliography, limitations) and by anyone asking how a study knows what it claims.
Neither goes through the command bus: there is nothing to undo about the fact that a question was
asked or a review was run. The writes still take the bus's project guard, as they land in the active workspace.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from prism_lca.api import edit_lane
from prism_lca.api.v1.deps import require_token
from prism_lca.engine import commands, lca, model_scope
from prism_lca.engine.research_log import ResearchLogStore
from prism_lca.engine.review_lag import review_lag
from prism_lca.engine.review_log import ReviewLogStore, gate_evidence

router = APIRouter(prefix="/provenance", tags=["provenance"], dependencies=[Depends(require_token)])


class ResearchLogRequest(BaseModel):
    database: str
    #: ``[{question, findings: [{text, sources: [url]}]}]`` — the shape research_web returns.
    entries: list[dict]


@router.get("/research", summary="What was researched for this model (questions + sourced findings)")
async def get_research(database: str) -> list[dict]:
    return ResearchLogStore().list(database)


@router.post("/research", summary="Record research results for a model (idempotent per finding)")
@edit_lane.route
def record_research(body: ResearchLogRequest) -> dict:
    model_scope.assert_model_write(body.database)
    with commands.project_guard():
        return ResearchLogStore().record(body.database, body.entries)


class ReviewLogRequest(BaseModel):
    database: str
    review: str
    #: Parts of the dossier that are missing: not collected, or not analysed.
    gaps: list[str] = []
    #: Parts shortened to fit, each named. Not missing: a second review of the same model cuts them alike.
    cuts: list[str] = []
    #: The in-app chat that ran the review; absent from an external client.
    chat: str | None = None
    #: The reviewer was stopped at its deadline and this is what it had written by then.
    partial: bool = False
    #: The model state the reviewer saw, as ``POST /model/fingerprint`` hashed it without methods before
    #: the dossier was read, and that hash's schema; absent when the hash could not be had.
    model_fingerprint: str | None = None
    fp_schema: int | None = None
    #: Whether every part of the dossier reached the reviewer; absent = yes unless ``gaps`` names a part.
    complete: bool | None = None
    #: What each tag in the dossier's frame named, ``{"S1": "Goal"}`` — only a review inside an unattended run
    #: that was told what was settled from outside has one.
    frame_tags: dict[str, str] | None = None


class ResolutionsRequest(BaseModel):
    database: str
    #: Omitted = the latest review; the usual case, since resolutions follow the review they answer.
    review_id: str | None = None
    #: ``[{id, finding, resolution: fixed|rejected|open, reason}]`` — ``id`` as the review tagged the finding (F3).
    resolutions: list[dict]


@router.get("/review", summary="A model's internal reviews (latest last), each marked if stale")
async def get_reviews(database: str) -> list[dict]:
    return ReviewLogStore().history(database, lca.model_generation())


@router.get("/review/lag", summary="The in-app assistant's structural changes to a model since its latest review")
def get_review_lag(database: str) -> dict:
    # A plain `def`: it reads the whole audit log, which belongs in the thread pool, not on the event loop.
    return review_lag(database)


@router.get("/review/{database}/evidence", summary="What a gate reads about a model's latest review; null without one")
def get_review_evidence(database: str) -> dict | None:
    # A plain `def`: it reads the log file, which belongs in the thread pool, not on the event loop.
    return gate_evidence(database)


@router.post("/review", summary="Record an internal review, stamped with the current model generation")
@edit_lane.route
def record_review(body: ReviewLogRequest) -> dict:
    model_scope.assert_model_write(body.database)
    # Stamped HERE, not by the caller: the generation is a backend counter the frontend never sees,
    # and it is what later turns "has the model changed since this review?" into a comparison.
    with commands.project_guard():
        return ReviewLogStore().record_review(
            body.database,
            body.review,
            gaps=body.gaps,
            cuts=body.cuts,
            generation=lca.model_generation(),
            chat=body.chat,
            partial=body.partial,
            model_fingerprint=body.model_fingerprint,
            fp_schema=body.fp_schema,
            complete=body.complete,
            frame_tags=body.frame_tags,
        )


@router.post("/review/resolutions", summary="Record the builder's outcome per review finding")
@edit_lane.route
def record_resolutions(body: ResolutionsRequest) -> dict:
    model_scope.assert_model_write(body.database)
    with commands.project_guard():
        return ReviewLogStore().record_resolutions(body.database, body.resolutions, review_id=body.review_id)
