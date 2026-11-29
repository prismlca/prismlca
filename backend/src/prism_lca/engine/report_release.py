"""Whether a report may leave the app as the finished document — decided from what is stored.

A chapter somebody other than the author wrote waits for the author's release, and a document with
such a chapter in it is a draft: every page says so, and the export asks first. Both decisions used
to be the Report page's — it counted the pending chapters it had last loaded and sent `draft` along —
so a chapter that changed after that load, or any caller that is not that page, exported a clean
document nobody had released. Here they are read off the stored chapters and today's numbers at the
moment of the export.

The author's release itself is judged here too (`status`): which chapters need one, and when a mark
stops covering what is stored. The per-chapter judgement (`judged`, `release`) is the one the freshness
check shows on the chapter rows, so the row and the export cannot disagree about the same chapter.
"""
from __future__ import annotations

from typing import Any

from prism_lca.engine import (
    report_gate,
    report_pipeline,
    report_record,
    report_staleness,
)
from prism_lca.engine.report_i18n import chapter_name
from prism_lca.engine.report_pipeline import RenderRequest
from prism_lca.engine.report_store import ReportStore
from prism_lca.errors import PrismError


def judged(section: dict[str, Any], report: dict[str, Any], data: dict[str, Any], known: list[str]) -> tuple[list[dict], str]:
    """What the freshness check finds under a chapter, and the remedy it needs: rewrite, review or none.

    The gate is asked only on a `review` verdict: it is arithmetic but not free, and "review" is the one
    verdict that promises a cheap repair. A located refusal joins the findings and leaves the chapter
    correctable; one no sentence carries makes it a rewrite (`report_gate.gate_block`).
    """
    found = report_staleness.verdicts(section, report, data, known)
    remedy = report_staleness.worst(found)
    if remedy == "review":
        block = report_gate.gate_block(section, report, data)
        if block is not None:
            found = [*found, block]
            if block["severity"] == "rewrite":
                remedy = "rewrite"
    return found, remedy


def status(section: dict[str, Any], remedy: str, current_values: str | None = None) -> tuple[str | None, str | None]:
    """Whether a chapter somebody else wrote stands released by its author, or still waits — and why.

    The gate verifies figures, placeholders and simple relations; it cannot verify what a sentence means.
    That remains the author's job, and this is the record of it: ``None`` for a chapter no model wrote
    (the author wrote it, there is nobody else to release it), ``"released"`` while the author's mark
    holds, ``"pending"`` otherwise.

    The mark holds only while two things are true. The wording is the one the author released — a patch,
    a rewrite or a hand edit lapses it — and the check reports nothing under it: the same placeholder text
    prints other figures after a recalculation, and a release that survived that would be a release of
    numbers the author never saw. Marks from older versions carry no ``release``
    flag; they record a reading, not a release, and count as pending until the author confirms once more.

    "Nothing under it moved" is read off the figures, not off the remedy: the first real use of this
    rule (V393) changed a parameter, five chapters reported "the numbers moved" at severity
    none, and every release stood — the remedy was still "none". So the mark records the ``values`` hash
    of the chapter's cited figures at release time (`components`), and the release holds only while the
    chapter's figures hash to the same. A mark without that hash is a reading, not a release.

    The second value says WHY a chapter is pending — the tooltip's text (V396). In the first real use of this rule three chapters stood on "expert review pending" with no visible finding
    at all: their release had lapsed because the figures had moved since it was given, and nothing on
    the row said so. Reasons: ``never`` (no release yet, or a reading from before the release existed),
    ``text`` (the wording changed since the release), ``values`` (the figures the chapter cites moved
    since the release), ``findings`` (the check reports something under it). None when released or when
    no model wrote the chapter.
    """
    if not report_record.needs_release(section):
        return None, None
    reviewed = section.get("reviewed") or {}
    if not reviewed.get("release") or not reviewed.get("values"):
        return "pending", "never"
    if (reviewed.get("text") or "") != (section.get("text") or ""):
        return "pending", "text"
    if current_values is not None and reviewed["values"] != current_values:
        return "pending", "values"
    if remedy != "none":
        return "pending", "findings"
    return "released", None


def release(section: dict[str, Any], remedy: str, report: dict[str, Any], data: dict[str, Any]) -> tuple[str | None, str | None]:
    """`status` against today's figures: the release holds only while the chapter's cited values stand."""
    values = report_staleness.components(section.get("text") or "", section.get("bindings") or {}, report, data)["values"]
    return status(section, remedy, values)


def waiting(report: dict[str, Any], data: dict[str, Any]) -> list[dict[str, Any]]:
    """The chapters with text that wait for the author's release, in document order."""
    known = report_gate.known_method_families()
    out = []
    for section in sorted(report.get("sections") or [], key=lambda s: s.get("order", 0)):
        if not (section.get("text") or "").strip():
            continue
        _found, remedy = judged(section, report, data, known)
        status, reason = release(section, remedy, report, data)
        if status == "pending":
            out.append({"section_id": section.get("id"), "title": chapter_name(section, report.get("lang", "en")), "reason": reason})
    return out


def refuse_gaps(missing: list[str], body: RenderRequest) -> None:
    """The export gate: a deliverable with "[missing: …]" in it is a decision, not a surprise.

    The preview stays ungated on purpose — it is the working view where gaps are *found*. Only what
    leaves the app as a document refuses, and `allow_gaps` is the explicit way through.
    """
    if not missing or body.allow_gaps:
        return
    shown = ", ".join(missing[:4]) + ("…" if len(missing) > 4 else "")
    raise PrismError(
        f"{len(missing)} placeholder(s) or reference(s) would print as gaps: {shown}",
        code="report_has_gaps",
        hint="Fix the chapters they sit in (the preview shows each gap), or export anyway with allow_gaps.",
    )


def deliverable(database: str, report_id: str, body: RenderRequest) -> tuple[dict, dict, dict, dict, bool]:
    """A stored report as it leaves the app (PDF, Typst project): definition, inputs, sources, render
    info — and whether it went out stamped as a draft.

    Refused while chapters wait for release unless the request says to export anyway (`allow_review`),
    and refused over gaps unless it allows those. Past either refusal the document is a draft whatever
    the request says about `draft`: the stamp follows the stored state, not the caller's last look at it.
    """
    # The numbers the chapters are judged against: the report's own snapshot, shared with the freshness
    # check the author has usually just looked at.
    request = RenderRequest(code=body.code, methods=body.methods, amount=body.amount, aggregate_by=body.aggregate_by)
    # What the judgement stands on: this definition and this state of the model, named BEFORE the numbers
    # are fetched — whatever moves from here on, a chapter or the model under it, shows at the end as a
    # document that is not the one that was judged.
    definition = ReportStore().get(database, report_id)
    judged_on = (definition.get("updated"), report_pipeline.snapshot_id_for(database, report_id, definition, request))
    report, data = report_pipeline.analysis_snapshot(database, report_id, request)
    pending = waiting(report, data)
    if pending and not body.allow_review:
        named = ", ".join(f"'{c['title']}'" for c in pending[:4]) + ("…" if len(pending) > 4 else "")
        raise PrismError(
            f"{len(pending)} chapter(s) written by a model wait for your approval: {named}.",
            code="report_release_pending",
            status_code=409,
            hint="Read them and approve the report, or export anyway — every page is then marked as a draft.",
        )
    draft = bool(body.draft or pending)
    report, inputs, sources, info = report_pipeline.document(
        database, report_id, body.model_copy(update={"draft": draft}), use_token=True
    )
    refuse_gaps(info["missing_placeholders"], body)
    if info["missing_placeholders"] and not draft:
        # Exported with holes on the author's say: a document like that is sent round, not handed over.
        # Typeset again with the stamp — the numbers come from the memo, so this costs no second study.
        draft = True
        report, inputs, sources, info = report_pipeline.document(
            database, report_id, body.model_copy(update={"draft": True})
        )
    if (report.get("updated"), report_pipeline.snapshot_id_for(database, report_id, report, request)) != judged_on:
        # A write landed between the judgement and the typesetting — to a chapter, or to the model, a
        # parameter or a scenario under it. The stamp would be about another text or other numbers: a
        # release holds for the figures it was given for, and these may be figures nobody released.
        raise PrismError(
            "The report or its model changed while it was being exported.",
            code="report_changed_during_export",
            status_code=409,
            hint="Export again.",
        )
    return report, inputs, sources, info, draft
