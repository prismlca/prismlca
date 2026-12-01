"""A report's outline changed by an agent outside the app: the routes behind `report_outline`.

Chapters added, renamed, moved and taken out, and the abbreviation list read and filled. What each
of them allows and refuses is the engine's (`engine/report_outline`); this file finds the report the
caller means, says who is calling — the client's name the app's MCP server sends with every request —
and, for the two routes that read the typeset document, makes sure the report's numbers are in memory
without holding the call longer than a tool call may take.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from prism_lca.api.v1.deps import require_token
from prism_lca.api.v1.report_external import calling_client
from prism_lca.engine import (
    report_addressing,
    report_outline,
    report_pipeline,
    report_snapshot,
    report_typst,
    report_wait,
)
from prism_lca.engine.report_pipeline import RenderRequest
from prism_lca.engine.report_store import ReportStore

router = APIRouter(prefix="/report/outline", tags=["report"], dependencies=[Depends(require_token)])


def _with(report_id: str, answer: dict) -> dict:
    """The answer with the report it is about — a caller may have left the report unnamed."""
    return {**answer, "report": {"id": report_id}}


class AddRequest(BaseModel):
    #: The report's id or name; may be left out while the model has exactly one.
    report: str | None = None
    kind: str
    title: str | None = None
    #: The chapter (id, kind or title) the new one follows; left out, it lands in reading order.
    after: str | None = None


@router.post("/{database}/add", summary="Add a chapter from outside the app")
def add_chapter(request: Request, database: str, body: AddRequest) -> dict:
    client = calling_client()
    report_id = report_addressing.report_id(database, body.report)
    return _with(report_id, report_outline.add(request, database, report_id, body.kind, body.title, body.after, client))


class RenameRequest(BaseModel):
    report: str | None = None
    #: The chapter, by id, kind or title.
    chapter: str
    #: The new heading; empty brings back the standard heading of the chapter's kind.
    title: str = ""


@router.post("/{database}/rename", summary="Give a chapter another heading from outside the app")
def rename_chapter(request: Request, database: str, body: RenameRequest) -> dict:
    client = calling_client()
    report_id = report_addressing.report_id(database, body.report)
    return _with(report_id, report_outline.rename(request, database, report_id, body.chapter, body.title, client))


class MoveRequest(BaseModel):
    report: str | None = None
    chapter: str
    after: str | None = None
    before: str | None = None


@router.post("/{database}/move", summary="Put a chapter after or before another from outside the app")
def move_chapter(request: Request, database: str, body: MoveRequest) -> dict:
    client = calling_client()
    report_id = report_addressing.report_id(database, body.report)
    return _with(
        report_id, report_outline.move(request, database, report_id, body.chapter, body.after, body.before, client)
    )


class ChapterRequest(BaseModel):
    report: str | None = None
    chapter: str
    #: The `text_version` the removal was decided on (`/describe`); a chapter that moved since is kept.
    text_version: str | None = None


def _numbers_in_memory(database: str, report_id: str) -> dict | None:
    """The report's data snapshot if it is in memory — never computed for a removal."""
    return report_snapshot.snapshot_get(report_wait.state_key(database, report_id))


@router.post("/{database}/remove", summary="Take back a chapter the caller added that has never had text")
def remove_chapter(request: Request, database: str, body: ChapterRequest) -> dict:
    client = calling_client()
    report_id = report_addressing.report_id(database, body.report)
    data = _numbers_in_memory(database, report_id)
    return _with(
        report_id,
        report_outline.take_out(
            request, database, report_id, body.chapter, client, own=True, data=data, asked_about=body.text_version
        ),
    )


@router.post("/{database}/delete", summary="Delete a chapter from outside the app — the author was asked")
def delete_chapter(request: Request, database: str, body: ChapterRequest) -> dict:
    client = calling_client()
    report_id = report_addressing.report_id(database, body.report)
    data = _numbers_in_memory(database, report_id)
    return _with(
        report_id,
        report_outline.take_out(
            request, database, report_id, body.chapter, client, own=False, data=data, asked_about=body.text_version
        ),
    )


@router.post("/{database}/describe", summary="What deleting a chapter would take — for the question to the author")
def describe_chapter(database: str, body: ChapterRequest) -> dict:
    report_id = report_addressing.report_id(database, body.report)
    return report_outline.describe(ReportStore().get(database, report_id), body.chapter)


class AbbreviationsRequest(BaseModel):
    report: str | None = None
    #: Abbreviation → what it stands for. Left out, the route only reads.
    expansions: dict[str, str] | None = None
    #: Seconds to wait for a cold report's numbers before answering "computing".
    wait: float | None = None


def _document(database: str, report_id: str) -> tuple[str, list[str]]:
    """The words of the typeset document and the units of its results — what the candidates are read from,
    by the same call as the app's own abbreviation routes."""
    _report, _inputs, sources, info = report_pipeline.document(database, report_id, RenderRequest())
    units = [str(r.get("unit") or "") for r in info["data"].get("results", [])]
    return report_typst.document_text(sources), [u for u in units if u]


@router.post("/{database}/abbreviations", summary="The abbreviations the document uses, read or explained")
def abbreviations(request: Request, database: str, body: AbbreviationsRequest) -> dict:
    client = calling_client()
    report_id = report_addressing.report_id(database, body.report)

    # Only the reading happens inside `steadily`: it may build an answer twice, and a store must not.
    def read(report: dict, _data: dict, _snapshot_id: str) -> tuple[dict, str, list[str]]:
        return (report, *_document(database, report_id))

    waiting, built = report_wait.steadily(
        database, report_id, report_wait.DEFAULT_WAIT_S if body.wait is None else body.wait, read
    )
    if built is None:
        return report_wait.computing(waiting)
    report, document, units = built
    head = {"state": "ready", "report": {"id": report.get("id"), "name": str(report.get("name") or "")}}
    if body.expansions is None:
        return {**head, **report_outline.abbreviations(report, document, units)}
    return {**head, **report_outline.explain(request, database, report, document, units, body.expansions, client)}
