"""A chapter edited by hand: what the edit records beside the text.

The writing paths store a text together with what it points at, what it was written against, who made
it and how it was accepted (`report_gate`). An edit in the chapter's text box, a figure caption changed
in the figure editor and an earlier wording put back arrive as a bare field of a patch — this module
works out the same record for them, so a chapter never carries the pins or the freshness record of a
wording it no longer has.
"""
from __future__ import annotations

from prism_lca.engine import (
    report_data,
    report_gate,
    report_patch,
    report_pipeline,
    report_prompts,
    report_record,
    report_revisions,
    report_staleness,
)
from prism_lca.engine.report_hotspots import best_effort
from prism_lca.engine.report_pipeline import RenderRequest
from prism_lca.errors import PrismError


def record(database: str, report_id: str, section_id: str, patch: dict) -> dict:
    """What this text points at, and what it was written against — the record a hand edit also gets.

    The writing paths have always stored both. This one stored `text` alone, so a chapter the author
    edited by hand kept the bindings of the sentence it no longer contains and got none for the
    sentence it now does. Both directions were wrong and both were silent: an orphaned binding put a
    permanent "out of date" badge on a healthy chapter, and a `{{hotspots.2.name}}` typed by hand
    followed *position* two instead of the process the author meant — which is precisely what the
    bindings exist to prevent.

    It then over-corrected: re-binding *everything* the chapter cites made one hand-fixed typo re-point
    every other sentence at today's ranking (V180). Measured case — a chapter that spelled out two
    incineration datasets by name and cited `{{hotspots.2.share_text}}` for one of them; the process had
    since slipped to rank six, the pin still held the figure to it, and correcting a word three
    paragraphs above would have printed rank three's share under the PET dataset's name, badge and all
    gone green. So the correction path's rule applies here too (`report_ai.section_patch`,
    `report_data.bindings_for`): a pin only moves when the sentence that made the claim is rewritten,
    and `report_patch.surviving_bindings` decides which sentences those are. A placeholder the author
    genuinely types anew is still bound against today's data, and one they delete still takes its
    binding with it — neither needs a pin to survive.

    Figure captions cite like the text but are pinned and recorded in their own namespace
    (`caption_bindings`/`caption_based_on`, `report_gate.caption_record`): a caption edit
    in the figure editor gets the caption half, under the same rule — a caption left word for word
    keeps its pins, a new or reworded one is bound against today's data, and every finding still open
    about the captions stays open. A text edit touches only the text half, so it can neither re-stamp
    a caption's finding nor let a caption pin decide what an index in the new text means. A figures
    patch that changes no caption (a reorder, a toggle) records nothing.

    Best-effort. An incomplete report cannot be rendered, and typing into a chapter has to keep
    working there; then the chapter stays unbound and unrecorded, exactly as it was before. Cheap in
    the normal case because the data snapshot is shared (`report_pipeline.analysis_snapshot`).

    Who made the wording is stamped first and does not wait for the numbers: the author did. Putting an
    earlier wording back is such an edit too — the chapter's list of earlier wordings recognises its
    text, hands its pins over here and its own record back in the store (`report_revisions`).
    """
    # The author made this wording. Only a text edit says so; a caption edit changes no sentence.
    made = {"changed": report_record.changed(report_record.AUTHOR)} if "text" in patch else {}
    after_fields: dict = {}
    if "text" in patch:
        after_fields["text"] = str(patch["text"] or "")
    if "figures" in patch:
        # Normalised as the store will normalise them, so the captions read here are the ones stored.
        # A spec the store refuses is refused there, in its words; nothing to record for it here.
        try:
            after_fields["figures"] = report_prompts.accept_figures(patch["figures"])
        except PrismError:
            return made
        # The store drops the legacy singular with a list write (`report_store.update_section`).
        after_fields["figure"] = None
    got = best_effort(lambda: report_pipeline.analysis_snapshot(database, report_id, RenderRequest()))
    if got is None:
        return made
    report, data = got
    # The chapter as it stands *before* this write — the snapshot reads the definition fresh, and this
    # runs ahead of the store, so its text and pins are the ones the edit started from.
    section = next((s for s in report.get("sections", []) if s.get("id") == section_id), None) or {}
    after = {**section, **after_fields}
    # The caption half: a caption edit records it; any other write that replaces `bindings` still
    # writes out a legacy chapter's caption pins first, or they would go with the text's.
    out = {
        **made,
        **(
            report_gate.caption_record(section, after, report, data)
            if "figures" in patch
            else report_staleness.caption_migration(section)
        ),
    }
    if "text" in patch:
        text = after_fields["text"]
        keep = report_patch.surviving_bindings(section.get("text") or "", text, section.get("bindings") or {})
        earlier = report_revisions.find(section, text)
        if earlier and earlier.get("bindings"):
            # An earlier wording put back: it means what it meant, under the pins it had.
            keep = earlier["bindings"]
        bindings = report_data.bindings_for(text, data, keep=keep)
        out.update(
            # A hand edit is a write: the chapters summarising this one should read it again (V423).
            written_sha=report_staleness.written_fingerprint({"text": text}),
            bindings=bindings,
            based_on=report_staleness.with_sources(
                report_staleness.components(text, bindings, report, data), after, report, data, section.get("lookups")
            ),
        )
    return out
