"""A report chapter written or changed by an agent outside the app: the two writing routes.

Behind the external agents' `report_edit` tool. `edit` judges a change against the contract between a
chapter's placeholders and the report's data and stores it when that holds; `revert` puts back the
wording the caller's own last edit replaced. What an edit records, keeps and refuses is the engine's
(`engine/report_external`); this file finds the report and the chapter the caller means, makes sure
the report's numbers are in memory without holding the call longer than a tool call may take, and says
who is calling — the client's name the app's MCP server sends with every request.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from prism_lca.api.v1.deps import require_token
from prism_lca.engine import report_addressing, report_external, report_pipeline, report_wait
from prism_lca.engine.commands import CURRENT_CLIENT
from prism_lca.engine.report_pipeline import RenderRequest
from prism_lca.engine.report_store import ReportStore
from prism_lca.errors import PrismError

router = APIRouter(prefix="/report/external", tags=["report"], dependencies=[Depends(require_token)])


def calling_client() -> str:
    """The external client this request speaks for; these routes are nobody else's."""
    client = CURRENT_CLIENT.get()
    if not client:
        raise PrismError(
            "This route stores a chapter under the name of the external client that sent it, and the request names none.",
            code="report_external_no_client",
            status_code=400,
        )
    return client


def _chapter(database: str, report_id: str, named: str) -> str:
    report = ReportStore().get(database, report_id)
    return str(report_addressing.chapters(report, [named])[0]["id"])


class EditRequest(report_external.ExternalEdit):
    #: The report's id or name; may be left out while the model has exactly one.
    report: str | None = None
    #: The chapter, by id, kind or title.
    chapter: str
    #: Seconds to wait for a cold report's numbers before answering "computing".
    wait: float | None = None


@router.post("/{database}/edit", summary="Change or write a chapter's text from outside the app")
def edit_chapter(request: Request, database: str, body: EditRequest) -> dict:
    client = calling_client()
    report_id = report_addressing.report_id(database, body.report)
    section_id = _chapter(database, report_id, body.chapter)
    # An edit is anchored to a snapshot the caller read; if that snapshot has been dropped from memory
    # since, it is rebuilt in the background and the caller asks again — the edit itself is never
    # repeated behind its back.
    waiting = report_wait.ready_within(
        database, report_id, report_wait.DEFAULT_WAIT_S if body.wait is None else body.wait
    )
    if waiting is not None:
        return report_wait.computing(waiting)
    report, data = report_pipeline.analysis_snapshot(database, report_id, RenderRequest())
    return {"state": "ready", **report_external.edit(request, database, report, data, section_id, body, client)}


class RevertRequest(BaseModel):
    report: str | None = None
    chapter: str


@router.post("/{database}/revert", summary="Take back the caller's own last edit of a chapter")
def revert_chapter(request: Request, database: str, body: RevertRequest) -> dict:
    client = calling_client()
    report_id = report_addressing.report_id(database, body.report)
    section_id = _chapter(database, report_id, body.chapter)
    return {"state": "ready", **report_external.revert(request, database, report_id, section_id, client)}
