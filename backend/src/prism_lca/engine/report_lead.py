"""The report's leading indicator, and which indicator every lead-relative or numbered part stands for.

The lead is the first of the report's indicators: `report["methods"][0]`, `results[0]` in its data. The
author picks it under "Scope & indicators", which moves that indicator to the front. No other field holds
it, because everything read against the lead already takes index 0: the summary figure, the flat
`first_result`, `contribution`, `contribution_subjects`, `hotspots`, `inventory` and `trade_offs` views,
the system model's shares, and a chapter's own figures drawn from those rows. The per-indicator tables
and figures are numbered by position instead (`f-lcia-2`, `t-contribution-1`), so a reorder hands their
numbers to other indicators.

Three readers need this spelled out:
- the writer, which was offered "the summary figure: every variant for the leading indicator" without the
  indicator's name, took climate change for granted and introduced an acidification chart as a climate one
  (`caution`, `named`);
- the staleness record, which noted the lead only for chapters citing `results.0`, so a sentence about a
  breakdown or a figure that follows the lead was not told when the lead moved (`cites_lead`, `targets`);
- the record of a chapter stored before these were recorded, which can answer for neither (`backfill`).
"""
from __future__ import annotations

import re
from typing import Any

from prism_lca.engine import report_data as rd
from prism_lca.engine import report_typst as rt

#: Data read against the lead whatever a chapter's pins say: the first indicator's flat views.
_LEAD_ROOTS = (
    "first_result", "results.0", "contribution", "contribution_subjects", "hotspots", "inventory", "trade_offs",
)

#: A chapter's own figure drawn from one of these rows follows the lead (`report_model.section_chart_key`).
LEAD_SOURCES = frozenset({"contribution.groups", "inventory.flows", "hotspots", "subjects"})

#: Labels that always show the lead, and the contribution pair numbered by indicator — bare for the lead,
#: `-<i>` for the indicator at position i, `-d<k>` for the chapter's own dimension.
_ALWAYS_LEAD = frozenset({"f-summary", "f-system-model", "t-inventory"})
_CONTRIBUTION = re.compile(r"[ft]-contribution(?:-d\d+)?(?:-hotspots)?(?:-(\d+))?")
_LCIA = re.compile(r"f-lcia-(\d+)")


def method_label(method: Any) -> str:
    """A stored method as one string, on either stored shape (a tuple or a "family / … " string)."""
    if isinstance(method, str):
        return method.strip()
    if isinstance(method, (list, tuple)):
        return " / ".join(str(p) for p in method)
    return str(method or "")


def label(data: dict[str, Any]) -> str:
    """The lead's full method path, as the data names it — empty without results."""
    return str(((data.get("results") or [{}])[0] or {}).get("method_label") or "")


def named(data: dict[str, Any]) -> str:
    """The lead as a writer should read it: the short name the document prints, then the full path.

    The short name is decided over the report's own indicators, not the installed catalogue the renderer
    sees; where the two could differ (a family whose middle segment names several indicators), the full
    path that follows is the identity.
    """
    lead = label(data)
    if not lead:
        return "the leading indicator"
    short = rt.short_method(lead, rt.indicator_labels(r.get("method") or [] for r in data.get("results") or []))
    return f"“{short}” ({lead})" if short and short != lead else f"“{lead}”"


def caution(data: dict[str, Any]) -> str | None:
    """What a writer needs to know about the lead before writing — only where there is a choice."""
    if len(data.get("results") or []) < 2:
        return None
    return (
        f"The leading indicator of this report is {named(data)}, set in the report's settings. It comes first "
        "in the results, the summary figure draws it, and `first_result`, `contribution`, `hotspots` and "
        "`inventory` are read against it. Where a sentence calls an indicator the leading or headline one, it "
        "is this one. Every other table and figure shows the indicator its own description names. The "
        "setting is the report's focus, not a finding that this category matters most."
    )


def cites_lead(paths: list[str]) -> bool:
    """Whether a chapter reads data that follows the lead — `report_staleness.cited_paths` of its text."""
    return any(p == root or p.startswith(root + ".") for p in paths for root in _LEAD_ROOTS)


#: The key every reference showing the lead is recorded under. They are one fact — whichever indicator
#: leads — and a key of their own would be a position: a chapter's own figure is numbered by its place
#: in the chapter, so deleting an earlier figure renamed the label a caption's warning was filed under.
LEAD = "lead"


def _key(ref: str, lead_figures: set[str]) -> tuple[str, int] | None:
    """Where a reference's indicator is recorded, and at which position of the indicators it sits — None
    for a reference that shows no single indicator (`t-lcia`, the heatmap)."""
    if ref in _ALWAYS_LEAD or ref in lead_figures:
        return LEAD, 0
    numbered = _CONTRIBUTION.fullmatch(ref) or _LCIA.fullmatch(ref)
    if numbered is None:
        return None
    index = int(numbered.group(1) or 0)
    return (LEAD, 0) if index == 0 else (ref, index)


def _own_lead_figures(section: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """A chapter's own figures drawn from rows of the lead, with their labels — the renderer's choice of
    list (`figures` when it has entries, else the legacy single `figure`)."""
    from prism_lca.engine.report_prompts import figure_label  # the one formula for those labels

    indexed = bool(section.get("figures"))
    specs = list(section.get("figures") or []) or ([section["figure"]] if section.get("figure") else [])
    return [
        (figure_label(str(section.get("id") or ""), i if indexed else None), spec)
        for i, spec in enumerate(specs)
        if isinstance(spec, dict) and str(spec.get("source") or "") in LEAD_SOURCES
    ]


def lead_figures(report: dict[str, Any]) -> set[str]:
    """The labels of every chapter's own figures that are drawn from rows of the lead."""
    return {label for section in report.get("sections") or [] for label, _spec in _own_lead_figures(section)}


def caption_refs(section: dict[str, Any]) -> list[str]:
    """A reference to each of a chapter's lead-drawn figures that carries a caption of its own.

    A caption never cites the figure it sits under, yet "Climate change across the variants" is a claim
    about which indicator that figure draws. Joined into the captions' text (`captions_text`), the
    reference makes the caption's record note it like any other (`targets`).
    """
    return [
        "{{ref:" + label + "}}"
        for label, spec in _own_lead_figures(section)
        if isinstance(spec.get("caption"), str) and spec["caption"].strip()
    ]


def refs_in(text: str) -> set[str]:
    """The labels a text's `{{ref:…}}` placeholders point at."""
    return {t[4:].strip() for t in rd.placeholders_in(text) if t.startswith("ref:")}


def keys_in(text: str) -> set[str]:
    """The keys `targets` could record for `text`, without the report: a chapter's own figure is taken to
    be lead-drawn, which is what `caption_refs` puts into a captions' text — for cutting a shared record
    down to what the captions answer for."""
    refs = refs_in(text)
    own = {ref for ref in refs if ref.startswith("f-section-")}
    return {key[0] for ref in refs if (key := _key(ref, own)) is not None}


def targets(text: str, report: dict[str, Any]) -> dict[str, str]:
    """The method each reference in `text` shows today, for every one that depends on the order of the
    report's indicators: under `LEAD` for those showing the lead, under its own label for one numbered by
    a later position. Empty for a text that cites none, so its record does not change."""
    refs = refs_in(text)
    if not refs:
        return {}
    methods = [method_label(m) for m in report.get("methods") or []]
    figures = lead_figures(report)
    keys = [key for ref in sorted(refs) if (key := _key(ref, figures)) is not None]
    return {name: methods[index] if index < len(methods) else "" for name, index in keys}


#: The finding a reference whose indicator moved raises — a kind of its own, so `keep_stale` can put the
#: one entry it was raised against back (`kept`) when a correction elsewhere re-stamps the chapter.
KIND = "targets"


def target_findings(stored: Any, current: dict[str, str]) -> list[dict[str, Any]]:
    """A reference whose indicator moved since the text was recorded: one finding per reference.

    `review`, not `rewrite`: the sentence around it may well be about the figure as a figure, and after
    the author chose a new lead it may even have become right. Somebody has to read it.
    """
    before = (stored or {}).get("targets") if isinstance(stored, dict) else None
    if not isinstance(before, dict):
        return []  # recorded before references were watched — `backfill` gives such records one
    return [
        {
            "kind": KIND,
            "severity": "review",
            "target": key,
            # A numbered reference is a token the sentence carries; the lead's are several, and none is
            # the one the finding is about.
            **({} if key == LEAD else {"path": f"ref:{key}"}),
            "message": (
                f"refers to tables or figures of the leading indicator, which was {before[key] or 'none'} "
                f"when this was written and is now {now or 'none'}"
                if key == LEAD
                else f"refers to {{{{ref:{key}}}}}, which showed {before[key] or 'nothing'} when this was "
                     f"written and now shows {now or 'nothing'} — the report's indicators were reordered"
            ),
        }
        for key, now in sorted(current.items())
        if key in before and before[key] != now
    ]


def kept(record: dict[str, Any], stored: dict[str, Any], finding: dict[str, Any]) -> dict[str, Any]:
    """A fresh record with the target an unanswered finding was raised against put back — otherwise a
    correction of another sentence would re-stamp it with today's indicator and bury the finding."""
    key = str(finding.get("target") or "")
    before = stored.get("targets") if isinstance(stored.get("targets"), dict) else {}
    if key not in before:
        return record
    return {**record, "targets": {**(record.get("targets") or {}), key: before[key]}}


def record(text: str, paths: list[str], report: dict[str, Any]) -> dict[str, Any]:
    """What a text's record notes about the lead and the order: `selection.lead_method` where it reads
    the lead's views, `targets` where it points at numbered or lead-bound tables and figures."""
    methods = report.get("methods") or []
    out: dict[str, Any] = {}
    if cites_lead(paths):
        out["lead_method"] = method_label(methods[0]) if methods else ""
    if found := targets(text, report):
        out["targets"] = found
    return out


def reordered(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """Whether a report update keeps the same indicators but changes their order."""
    old = [method_label(m) for m in before.get("methods") or []]
    new = [method_label(m) for m in after.get("methods") or []]
    return old != new and sorted(old) == sorted(new)


def backfill(section: dict[str, Any], before: dict[str, Any]) -> dict[str, Any]:
    """Section fields that give a record what it would note today, where it does not note it yet.

    Written at the moment the order changes, against the order it changes FROM — the last one the chapter
    was checked under. Later the record could not be completed: the order it relied on is gone, and a
    chapter that pointed at `t-contribution` as acidification would print climate change with no finding.
    That covers records stored before these fields existed, and references a record missed — a chapter's
    own figure added after its text was recorded. What a record already notes is kept as it is.

    A chapter whose captions have no record of their own reads their baseline out of the text's
    (`report_staleness.caption_state`), so the captions' references are completed there.
    """
    from prism_lca.engine import report_staleness as rs  # the record's own readers

    text, captions = str(section.get("text") or ""), rs.captions_text(section)
    shared = "caption_bindings" not in section
    patch: dict[str, Any] = {}
    for field, cited in (("based_on", text + ("\n\n" + captions if shared else "")), ("caption_based_on", captions)):
        stored = section.get(field)
        if not isinstance(stored, dict) or not cited.strip():
            continue
        noted = record(cited, rs.cited_paths(cited), before)
        selection = dict(stored.get("selection") or {})
        changed = dict(stored)
        if "lead_method" in noted and "lead_method" not in selection:
            changed["selection"] = {**selection, "lead_method": noted["lead_method"]}
        if "targets" in noted:
            changed["targets"] = {**noted["targets"], **(stored.get("targets") or {})}
        if changed != stored:
            patch[field] = changed
    return patch


def complete_records(stored: dict[str, Any], patch: dict[str, Any]) -> None:
    """Before a report update lands: when it reorders the indicators, `backfill` every chapter in place.

    Run by the store under the lock of the update itself (`ReportStore.update`), against the chapters as
    they are stored at that moment, so no write between a read and this one is overwritten. A locked
    chapter is completed too: the lock keeps its text, and this changes no text — it only lets the check
    say that a figure the frozen sentence names now shows another indicator.
    """
    if "methods" not in patch or not reordered(stored, patch):
        return
    for section in stored.get("sections") or []:
        section.update(backfill(section, stored))
