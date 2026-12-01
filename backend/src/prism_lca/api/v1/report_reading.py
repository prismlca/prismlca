"""Reports for a reader outside the app: list them, read chapters in full, search their values.

The three routes behind the external agents' `report_read` tool; the list also tells an assistant
which report and chapter a name means before it opens the Report page there. They only read — nothing
here stores, stamps or marks anything — and they answer for one model: a report is found by its id or
its name among that model's reports and nowhere else, so a caller working on one model cannot reach
another model's report by guessing an id.

`read` and `find` need the report's numbers, which may take minutes to compute when nobody has asked
for them yet. Neither waits for that longer than a tool call may take (`engine/report_wait`): a cold
report answers "computing" with the progress of the build, and the same call a little later is served.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from prism_lca.api.v1.deps import require_token
from prism_lca.engine import (
    report_addressing,
    report_figure_rows,
    report_find,
    report_links,
    report_pipeline,
    report_portions,
    report_reading,
    report_rebase,
    report_snapshot,
    report_wait,
)
from prism_lca.engine.report_i18n import normalise
from prism_lca.engine.report_pipeline import RenderRequest
from prism_lca.engine.report_store import ReportStore
from prism_lca.errors import PrismError

router = APIRouter(prefix="/report/reading", tags=["report"], dependencies=[Depends(require_token)])


def _reports(database: str) -> list[dict]:
    # One read of the store for all of them: a report carries its cover image, and loading the file
    # once per report made a model with a handful of reports slow to list.
    return list(ReportStore().snapshot_database(database) or [])


@router.get("/{database}", summary="A model's reports with their chapters, as an outside reader lists them")
def list_for_reading(database: str, judged: bool = False) -> dict:
    reports = _reports(database)
    if not judged:
        # Whoever only looks a report or a chapter up by its name (the tools that write, the jump to a
        # chapter) asks for no verdicts and pays for none.
        return report_reading.listing(database, reports)
    # The list computes no study. A report whose numbers are in memory anyway is judged, so that its
    # list says what the Report page shows beside each chapter; a cold one says that it was not.
    verdicts_of: dict[str, dict[str, str]] = {}
    for listed in reports:
        report_id = str(listed.get("id"))
        try:
            # The key from the definition already in hand: asking the store for each report again read
            # the whole file once per report, cover images and earlier wordings included — also for a
            # model none of whose reports is in memory.
            key = report_snapshot.snapshot_key(database, report_id, listed, RenderRequest())
            if not report_wait.judgeable(key):
                continue
            report, data = report_pipeline.analysis_snapshot(database, report_id, RenderRequest())
            verdicts = report_reading.remedies(report, data)
            # Judged on one state from first line to last, or not at all (the model may have moved).
            if report_snapshot.snapshot_key(database, report_id, report, RenderRequest()) == key:
                verdicts_of[report_id] = verdicts
        except PrismError:
            # A report the model cannot compute right now is listed all the same, unjudged.
            continue
    return report_reading.listing(database, reports, verdicts_of)


class ReadRequest(BaseModel):
    #: The report's id or name; may be left out while the model has exactly one.
    report: str | None = None
    #: Chapters by id, kind or title; all of them when left out.
    chapters: list[str] | None = None
    #: Seconds to wait for a cold report's numbers before answering "computing".
    wait: float | None = None
    #: Only these parts of each chapter (text, printed, brief, links, renders) — how a chapter too
    #: large for one answer is read in several.
    parts: list[str] | None = None
    #: Where the first of those parts goes on: an index into links or renders, a character offset
    #: into the text.
    part_from: int = 0


def _parts(parts: list[str] | None) -> list[str] | None:
    try:
        report_portions.wanted_parts(parts)
    except KeyError as exc:
        raise PrismError(
            f"A chapter has no part {exc.args[0]!r}.",
            code="report_part_unknown",
            status_code=422,
            hint=f"Parts: {', '.join(report_portions.PARTS)}.",
        ) from None
    return parts


def _printed_blocks(database: str, report_id: str, report: dict, data: dict) -> list[dict]:
    """The document as blocks, with every chart the app would draw standing in its place.

    Typeset from the same inputs as an export (`report_pipeline.document`) — only the drawings are
    stand-ins: the backend never draws, and a reader of rows needs none.
    """
    charts = report_figure_rows.drawn(report, data, normalise(report.get("lang")))
    _report, _inputs, _sources, info = report_pipeline.document(
        database, report_id, RenderRequest(figures={key: "<svg/>" for key in charts})
    )
    return list(info.get("blocks") or [])


@router.post("/{database}/read", summary="Chapters in full: source, printed text, links, tables, figures, brief")
def read_for_reading(database: str, body: ReadRequest) -> dict:
    report_id = report_addressing.report_id(database, body.report)
    # Before anything is computed: a chapter nobody has is refused without paying for a study.
    report_addressing.chapters(ReportStore().get(database, report_id), body.chapters)
    parts = _parts(body.parts)

    def answer(report: dict, data: dict, snapshot_id: str) -> dict:
        report_addressing.chapters(report, body.chapters)
        return report_reading.read(
            report,
            data,
            body.chapters,
            blocks=_printed_blocks(database, report_id, report, data),
            snapshot_id=snapshot_id,
            parts=parts,
            part_from=body.part_from,
        )

    waiting, built = report_wait.steadily(
        database, report_id, report_wait.DEFAULT_WAIT_S if body.wait is None else body.wait, answer
    )
    return report_wait.computing(waiting) if built is None else {"state": "ready", **built}


class FindRequest(BaseModel):
    report: str | None = None
    #: A printed figure ("62.0 %"), a name ("glass") or part of a path.
    query: str = ""
    #: A chapter (id, kind or title) whose own placeholders are searched as well.
    chapter: str | None = None
    #: The whole list of citable paths instead of a search (cut by `under`, paged by offset/limit).
    catalogue: bool = False
    under: str = ""
    offset: int = 0
    limit: int = report_find.DEFAULT_LIMIT
    wait: float | None = None


@router.post("/{database}/find", summary="A printed figure or a name → the placeholders that print it")
def find_for_reading(database: str, body: FindRequest) -> dict:
    report_id = report_addressing.report_id(database, body.report)
    if not body.catalogue and not body.query.strip():
        raise PrismError(
            "Pass a query — a printed figure, a name or part of a path — or catalogue=true for the whole list.",
            code="report_find_empty",
            status_code=422,
        )
    def answer(report: dict, data: dict, _snapshot_id: str) -> dict:
        lang = normalise(report.get("lang"))
        in_text = None
        if body.chapter and body.chapter.strip():
            section = report_addressing.chapters(report, [body.chapter])[0]
            stored = str(section.get("text") or "")
            bindings = section.get("bindings") or {}
            in_text = report_links.links(stored, report_rebase.rebase(stored, data, bindings), data, lang, bindings)
        return {
            "report": {"id": report.get("id"), "name": str(report.get("name") or "")},
            **report_find.find(
                data,
                lang,
                body.query,
                in_text=in_text,
                whole=body.catalogue,
                under=body.under,
                offset=body.offset,
                limit=body.limit,
                budget=report_reading.ANSWER_CHARS,
            ),
        }

    waiting, built = report_wait.steadily(
        database, report_id, report_wait.DEFAULT_WAIT_S if body.wait is None else body.wait, answer
    )
    return report_wait.computing(waiting) if built is None else {"state": "ready", **built}
