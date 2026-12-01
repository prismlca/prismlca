"""The document plan: which chapter of a report covers what, and which chapters a writer may lean on.

Most chapters are written blind and in parallel, so each writer is told what stands where: the
chapters with one clause each, the chapter that settles each framing fact (`settled_elsewhere`), the
chapter that tells each finding in full (`told_elsewhere`) — and, for the two chapters whose job is to
sum the others up, the stored text of the chapters worth reading. The writing brief
(``report_prompts``), the external agents' reading of a report (``report_reading``) and the staleness
record (``report_staleness``) all ask the same questions here, so they cannot answer them differently.
"""

from __future__ import annotations

from typing import Any

from prism_lca.engine import report_kinds
from prism_lca.engine.report_i18n import kind_title

#: Chapters whose job is to sum up the others, and which therefore get to read them. Derived from
#: the ChapterKind registry (in registry order, which reproduces the historical tuples exactly), like
#: the two tables below — three of the seven per-kind tables the registry replaced.
SUMMARISING = tuple(k.kind for k in report_kinds.KINDS if k.summarising)

#: Chapters worth showing them: the results and their interpretation. Not the annex, the references or
#: the glossary — a table of parameters adds length to the brief and nothing to a summary.
WORTH_READING = tuple(k.kind for k in report_kinds.KINDS if k.worth_reading)


#: What each kind of chapter is for, in one clause — the document plan handed to every writer.
#:
#: Deliberately terse: the point is not to teach a writer what an inventory chapter is (its own prompt
#: does that) but to tell it that one EXISTS, elsewhere, so it can point instead of repeat. The free
#: `prose` chapter has no fixed job and therefore no entry (its `covers` is empty in the registry).
_KIND_COVERS = {k.kind: k.covers for k in report_kinds.KINDS if k.covers}

#: What the `prose` chapter covers on its standard prompt: there it is the interpretation. With a prompt
#: of the author's own it has no job the plan could name, and stays out of it as before.
_INTERPRETATION_COVERS = (
    "why the results come out as they do: the mechanisms behind the leading contributors, the "
    "assumptions they rest on, and published studies"
)

#: The findings an analysis chapter tells in full, and which chapter that is — the other half of the
#: repetition. With the framing facts settled once, the same phase shares, scenario spreads and proxy
#: caveats still came back in four or five chapters, because the chapter prompts send several writers
#: after them and nothing said whose they are. Listed only where the report has that chapter, so a
#: report without a contribution analysis leaves the breakdown to whoever needs it.
_TOLD_IN = {
    "which phases, processes and emissions carry each indicator": "contribution",
    "how far the variants spread, and on which assumption": "interpretation_checks",
    "data quality — generic figures, proxies, geography": "interpretation_checks",
    "what the study cannot support": "limitations",
    "why the leading contributors lead, and how the results compare with published studies": "prose",
}

#: The framing facts the report fixes once, and where. Restated in every chapter, they are four fifths
#: of the document's repetition.
_SETTLED_IN = {
    "functional unit": "goal_scope",
    "system boundaries": "goal_scope",
    "cut-off criteria": "goal_scope",
    "allocation": "goal_scope",
    "impact assessment method": "methods",
    "background database": "goal_scope",
}


def document_plan(section: dict[str, Any], report: dict[str, Any], lang: str) -> dict[str, Any]:
    """The chapters of this report and what each is for — for a writer that cannot read them.

    Seven of nine chapters get no `written_siblings`: they are written blind, in parallel, and a writer
    that does not know a Goal & Scope chapter exists has no choice but to define the functional unit
    again. It did, five times over, in a wood-stain report (V256) — that is not
    carelessness, it is the only move available.

    So each writer is told what stands where. Not the text: the text is what `written_siblings` is for
    and costs a place in the context window. A list of clauses is enough to turn "define it again" into
    "point at chapter 2". `settled_elsewhere` does it for the framing facts, `told_elsewhere` for the
    findings an analysis chapter tells in full.
    """
    chapters: list[dict[str, str]] = []
    # Every chapter of a kind that has a job: where that kind's findings are told. A kind can have more
    # than one — a second contribution analysis splits by another dimension — and each tells its own.
    homes: dict[str, list[dict[str, Any]]] = {}
    for other in sorted(report.get("sections") or [], key=lambda x: x.get("order", 0)):
        kind = str(other.get("kind") or "")
        covers = _covers(other)
        if not covers:
            continue
        title = str(other.get("title") or "").strip() or kind_title(kind, lang)
        entry = {"title": title, "covers": covers}
        if other.get("id") == section.get("id"):
            entry["this_one"] = "yes"
        chapters.append(entry)
        homes.setdefault(kind, []).append({"id": other.get("id"), "title": title})
    present = {str(o.get("kind") or "") for o in (report.get("sections") or [])}
    settled = {
        what: kind_title(where, lang)
        for what, where in _SETTLED_IN.items()
        if where in present and where != section.get("kind")
    }
    own = section.get("id")
    told = {
        what: ", ".join(home["title"] for home in homes[where])
        for what, where in _TOLD_IN.items()
        if where in homes and (own is None or all(home["id"] != own for home in homes[where]))
    }
    return {"chapters": chapters, "settled_elsewhere": settled, "told_elsewhere": told}


def _covers(section: dict[str, Any]) -> str:
    """What one chapter covers in the plan, or "" when it has no job the plan could name."""
    kind = str(section.get("kind") or "")
    if kind == "prose":
        return "" if section.get("prompt_override") else _INTERPRETATION_COVERS
    return _KIND_COVERS.get(kind, "")


def written_siblings(section: dict[str, Any], report: dict[str, Any]) -> list[dict[str, str]]:
    """The chapters an executive summary or conclusion should have read, in document order.

    Handed over **as stored**, with their placeholders unresolved — `{{results.0.score}}`, not the number
    it prints. That is the whole trick: a summary that copies a placeholder stays correct when the model
    is recomputed, and it also survives the gate, which refuses a literal number that is not in the
    metadata whitelist. Handing over the *rendered* text would produce a chapter full of frozen figures
    that the check then rejects, one revision round at a time.

    Empty until the other chapters exist, which is why "Write all chapters" writes these two last.
    """
    return [
        {"title": other.get("title") or other.get("kind") or "", "text": str(other.get("text") or "").strip()}
        for other in read_siblings(section, report)
    ]


def read_siblings(section: dict[str, Any], report: dict[str, Any]) -> list[dict[str, Any]]:
    """The stored chapters a summarising chapter reads, in document order: those worth reading that
    have text. One answer for the brief that hands them over and the staleness record that hashes them."""
    if section.get("kind") not in SUMMARISING:
        return []
    return [
        other
        for other in sorted(report.get("sections", []), key=lambda x: x.get("order", 0))
        if other.get("id") != section.get("id")
        and other.get("kind") in WORTH_READING
        and str(other.get("text") or "").strip()
    ]
