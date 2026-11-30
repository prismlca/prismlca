"""Which report and which chapters a caller from outside the app means — and the answer when none fits.

An external agent names a report by its id or its name and a chapter by its id, its kind or its
title; both are looked for among the reports of one model and nowhere else, so a caller working on
one model cannot reach another model's report by guessing an id. A name that fits nothing, or more
than one thing, is refused with the list to choose from: the caller's next call is then the right one.
"""
from __future__ import annotations

from prism_lca.engine import report_reading
from prism_lca.engine.report_store import ReportStore
from prism_lca.errors import PrismError


def report_id(database: str, named: str | None) -> str:
    """The id of the report a caller means: its id, its name, or the model's only report when unnamed."""
    reports = ReportStore().list_reports(database)
    listed = ", ".join(f"“{r.get('name') or 'untitled'}” ({r['id']})" for r in reports) or "none"
    wanted = (named or "").strip()
    if not wanted:
        if len(reports) == 1:
            return str(reports[0]["id"])
        raise PrismError(
            f"The model '{database}' has {len(reports) or 'no'} report{'s' if len(reports) != 1 else ''}"
            + ("; say which one." if reports else "."),
            code="report_not_named" if reports else "report_not_found",
            status_code=404,
            hint=f"Reports of this model: {listed}." if reports else "Reports are created by the user on the Report page.",
        )
    hits = [r for r in reports if r["id"] == wanted] or [
        r for r in reports if str(r.get("name") or "").strip().casefold() == wanted.casefold()
    ]
    if len(hits) != 1:
        raise PrismError(
            f"No report '{wanted}' for model '{database}'." if not hits else f"Several reports are called '{wanted}'; use an id.",
            code="report_not_found",
            status_code=404,
            hint=f"Reports of this model: {listed}.",
        )
    return str(hits[0]["id"])


def free_name(database: str, wanted: str | None) -> str | None:
    """`wanted`, or "`wanted` (2)", "(3)" … while a report of this model already carries the name.

    A new report takes its name from the study, so a model's second report was called exactly like
    its first. A report is told from another by its name everywhere a person meets it — in the Report
    page's picker, on the card that asks before an agent deletes a chapter — and an agent had to fall
    back to ids. The author can still give two reports one name; a new one no longer starts out so.
    """
    name = (wanted or "").strip()
    taken = {str(r.get("name") or "").strip().casefold() for r in ReportStore().list_reports(database)}
    if not name or name.casefold() not in taken:
        return wanted
    return next(f"{name} ({n})" for n in range(2, len(taken) + 3) if f"{name} ({n})".casefold() not in taken)


def chapters(report: dict, wanted: list[str] | None) -> list[dict]:
    try:
        return report_reading.resolve_chapters(report, wanted)
    except KeyError as exc:
        listed = ", ".join(
            f"{h['title']} ({h['id']})"
            for h in (report_reading.chapter_head(s, report) for s in report_reading.resolve_chapters(report, None))
        )
        raise PrismError(
            f"No chapter {exc.args[0]!r} in this report.",
            code="report_section_not_found",
            status_code=404,
            hint=f"Its chapters: {listed}.",
        ) from None



__all__ = ["chapters", "free_name", "report_id"]
