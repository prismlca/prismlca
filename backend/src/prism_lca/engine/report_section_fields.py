"""Which fields a stored chapter takes in an update, and which of them the author's lock freezes.

The lock exists so that a wording a reviewer signed off is not overwritten — by a new write, a hand edit or an
agent from outside. It freezes the text and everything recorded *with* the text (`CONTENT_FIELDS`). The rest of
`SECTION_FIELDS` stays open on a locked chapter: how it is presented, how its next text is to be written, and
bookkeeping about the reading — none of it changes a sentence the reviewer read. The store refuses any other
field by name, because a misspelt one used to be stored nowhere and answered as if it had been.
"""

from __future__ import annotations

# `lookups` and `findings` are the acceptance evidence: what the writer looked up (the gate
# accepts a quoted fact only against them, including at patch time) and which advisory findings
# were on the table when the text was stored.
CONTENT_FIELDS = frozenset({
    "text", "source", "model", "generated_at", "based_on", "bindings", "figure",
    "lookups", "findings",
    # What the second reader checked and how each point ended — written with the text
    # it read, so it is a content key like the evidence above.
    "ai_review",
    # The text as last WRITTEN (writer store, hand edit) — what summarising chapters
    # compare against; a correction leaves it alone (V423).
    "written_sha",
    # Who wrote the chapter from outside the app, who made its present wording and
    # how that wording was accepted (`report_record`) — written with the text.
    "client", "changed", "accepted",
})

SECTION_FIELDS = CONTENT_FIELDS | frozenset({
    "title", "locked", "prompt_override", "extra_instructions", "kind",
    # "This is how I knew it": the text the author last read, kept so PrismLCA can show what has
    # moved since. Not a content key — marking a chapter read changes no sentence, and it must
    # work on a frozen chapter too, which is exactly where a reviewer works.
    "reviewed",
    # "A correction round has already run against this wording, and here is what it refused."
    # Not a content key either: it changes no sentence, and it is bookkeeping *about* an
    # attempt rather than a claim about the numbers — the freshness record stays the sole
    # authority on whether the chapter is stale (api/v1/report_ai.section_correction_tried).
    "correction_tried",
    # The chapter's own figures, in the order they are drawn. Not a content key: a figure is a
    # drawing *of* the numbers, so adding one to a frozen chapter changes no reviewed sentence —
    # and a reviewer who froze the text should still be able to say how it is illustrated.
    "figures",
    # The captions' own pins and record, written with a caption edit. Not content
    # keys, for the same reason `figures` is not: a caption can be reworded on a frozen
    # chapter, and its pins have to follow it — they touch nothing the text claims.
    "caption_bindings",
    "caption_based_on",
    # Appendix only: how many inventory rows its table lists. 0 = every characterised flow, which is
    # thousands on an ecoinvent-backed model — the author's call, not ours.
    "inventory_rows",
    # Results chapter only: how its matrix is set, and which indicators get a chart of their
    # own. Presentation, like `figures` — it cannot be wrong about a number, so it is not a
    # content key and may be changed on a frozen chapter.
    "table_layout",
    "per_indicator_charts",
    # Contribution chapter only: the indicators it leaves out, by method label. Presentation
    # too — dropping one changes no number, and a label survives a reordered method list.
    "hidden_indicators",
    # Inventory chapter only: which of its parts are shown, and how much of each note.
    "inventory_parts",
    "inventory_detail",
    # Contribution chapter: the hotspot table under each breakdown, and a breakdown dimension
    # of the chapter's own (a second contribution chapter by another tag family; empty = the
    # report's). Presentation and scope of one chapter, never a claim about a number.
    "hotspots",
    "aggregate_by",
    # System-model chapter: what the figure draws and how it is coloured.
    "background_tier",
    "per_process",
    "colour_by",
    "edge_amounts",
    # Introduction and interpretation: whether the writer may search the literature (absent = it
    # may). How the next text is written, not a claim in this one, so a frozen chapter keeps it.
    "literature_search",
})
