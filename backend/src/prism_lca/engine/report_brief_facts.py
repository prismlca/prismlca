"""The values a chapter writer is shown — the counterpart of the placeholder paths it may cite.

`brief_facts` selects them from the report's snapshot: the study, the results per variant, the
breakdowns per indicator and per variant, the hotspots, the checks, the model's own documentation and
the build's research log, each capped so no single long text can crowd out the numbers. Some blocks go
only to the chapters that can use them (`SPECIALIST_FACTS`). The brief around them — the prompt, the
offered tables and figures, the cautions — is `report_prompts.build_brief`.
"""
from __future__ import annotations

from typing import Any

from prism_lca.engine import report_sources


def _cap(text: object, limit: int) -> str:
    value = str(text or "")
    return value if len(value) <= limit else value[: limit - 1] + "…"


#: Fact blocks that only some chapters can use, and which chapters those are. Everything not named
#: here goes to every chapter, which is the safe default: the gate judges a text against the full
#: `data`, so trimming the *brief* can never turn a true sentence into a refused one — it can only
#: leave a writer without material, and that is the failure this map has to stay conservative about.
#:
#: Measured on the LCIA chapter of a wood-stain report: the single largest block in its
#: brief was `web_research` — 12.7k characters, a quarter of everything it was shown — the research
#: log of the MODELLING run, which an impact-assessment chapter has no use for whatever. `review` sat
#: beside it, and since M4.2 a chapter that so much as mentions the internal review is refused: it was
#: handing every writer a trap along with the noise (V259).
SPECIALIST_FACTS: dict[str, frozenset[str]] = {
    # Where the study's sourced findings are actually printed or cited in words — and where the literature
    # is discussed: the introduction's background, the interpretation's comparison with published studies.
    "web_research": frozenset({"references", "inventory", "limitations", "introduction", "prose"}),
    # The internal review's open findings are limitations material and nothing else's.
    "review": frozenset({"limitations"}),
    # Why each input was chosen — a proxy, a sign, one of two equivalent datasets: the subject of the
    # inventory, of the consistency check and of an interpretation that weighs what its hotspots rest on.
    # Elsewhere they only lengthen the brief.
    "exchange_notes": frozenset({"inventory", "interpretation_checks", "prose"}),
}


def exchange_notes(data: dict[str, Any]) -> list[dict[str, Any]]:
    """The comments on the foreground's exchanges as a chapter is shown them: process by process, capped
    per note and in number, because a large model with a reason on every input would crowd the brief."""
    notes = [
        {"process": p.get("name"), "input": n.get("input"), "location": n.get("location") or None,
         "note": _cap(n.get("note"), 400)}
        for p in data.get("foreground") or [] for n in (p.get("exchange_notes") or []) if n.get("note")
    ]
    return notes[:40]


#: The chapters that compare variants, and so are shown each variant's split by phase. Everywhere else
#: it would only lengthen the brief: twelve indicators of eight variants are several thousand tokens.
VARIANT_SPLIT_KINDS = frozenset(
    {"lcia", "contribution", "interpretation_checks", "prose", "conclusions", "summary"}
)


def _variant_splits(view: dict[str, Any]) -> list[dict[str, Any]]:
    """One indicator's breakdown per variant, as a writer is shown it: the head of each split, by name
    and share, under the variant's own path (``contributions.<i>.subjects.<j>``)."""
    return [
        {
            "label": s.get("label"),
            "groups": [
                {"label": g.get("label"), "share_percent": g.get("share_percent")}
                for g in (s.get("groups") or [])[:6]
            ],
        }
        for s in (view.get("subjects") or [])[:8]
    ]


def brief_facts(data: dict[str, Any], kind: str = "") -> dict[str, Any]:
    """The values a chapter writer is shown — the counterpart of the paths in `placeholder_paths`.

    This selection used to live in the frontend (`reportWriter.ts`, `factsFor`) and had drifted from
    the prompts: the inventory prompt told the writer to read the process notes and the parameter
    comments, the LCIA prompt said trade-offs were "listed for you", the checks prompt said to quote
    `checks` — and none of the three was in what the frontend handed over, while the gate judged the
    text against the full snapshot. The writer could copy placeholder *paths* blind, but every
    judgement ("the spread is narrow", "this rests on an estimate") was a guess. Built server-side
    now, next to the prompts and the gate, so the three cannot drift apart again.

    Capped, not complete: the full snapshot on a rich comparison is bigger than a chapter deserves,
    and the tail of every list is noise for prose. The caps are per-field so no single long
    description can crowd out the numbers.
    """
    facts: dict[str, Any] = {
        "study": data.get("study") or {},
        "activity": data.get("activity"),
        "amount": data.get("amount"),
        "results": data.get("results"),
        "subjects": [
            {
                "label": s.get("label"),
                # What a lookup about this variant is called with: `explain_result` takes the process code
                # and, for a variant, its scenario — the writer had the name and nothing to call with.
                **{k: s[k] for k in ("code", "scenario") if s.get(k)},
                "results": s.get("results"),
            }
            for s in (data.get("subjects") or [])
        ],
        "contribution": (
            {
                "dimension": (data.get("contribution") or {}).get("dimension"),
                "unit": (data.get("contribution") or {}).get("unit"),
                # The tail of a contribution list is noise for prose; the head is what gets discussed.
                "groups": ((data.get("contribution") or {}).get("groups") or [])[:10],
            }
            if data.get("contribution")
            else None
        ),
        # One breakdown per indicator — which phase leads *each* indicator is the sentence the LCIA
        # prompt asks for, and it cannot be said from the lead indicator's breakdown alone. With every
        # variant's split beside it where the report compares variants: shown the baseline alone, a
        # conclusions chapter wrote that whether the order of the phases moves "was not checked,
        # because the contributions by phase exist only for the baseline" — the snapshot had them all.
        "contributions": [
            {
                "index": c.get("index"),
                "method_label": c.get("method_label"),
                "unit": c.get("unit"),
                "groups": (c.get("groups") or [])[:8],
                **(
                    {"subjects": _variant_splits(c)}
                    if len(c.get("subjects") or []) > 1 and (not kind or kind in VARIANT_SPLIT_KINDS)
                    else {}
                ),
            }
            for c in (data.get("contributions") or [])[:12]
        ],
        # The evidence a real interpretation rests on: which dataset, which emission — with the
        # leading hotspots' own dataset descriptions and attributed inputs.
        "hotspots": (data.get("hotspots") or [])[:8],
        "inventory": (
            {
                "method": (data.get("inventory") or {}).get("method"),
                "unit": (data.get("inventory") or {}).get("unit"),
                "flows": ((data.get("inventory") or {}).get("flows") or [])[:8],
            }
            if (data.get("inventory") or {}).get("flows")
            else None
        ),
        # The three ISO 14044 §4.5 checks as numbers — whether a spread is wide is a judgement the
        # writer can only make while looking at it.
        "checks": data.get("checks"),
        "trade_offs": data.get("trade_offs"),
        # The model's own documentation: what the inventory chapter is told to read the pattern from.
        "foreground": [
            # The reference product beside the name because the inventory chapter now *writes* these
            # processes rather than printing their notes under them: "what this process
            # makes" is half of what a description has to say, and the writer could not see it.
            {"name": p.get("name"), "product": p.get("product"),
             "description": _cap(p.get("description"), 700)}
            for p in (data.get("foreground") or [])[:20]
        ],
        "parameters": [
            {
                # Its own path, because the writer otherwise counts. `placeholder_paths` shows one
                # example index per list ("the shape repeats"), and a report that wanted a U-value
                # arrived at `parameters.16` by counting the entries of this list (V182) — right that
                # time, and one insertion away from naming another parameter's figure. Stating it is
                # a line of JSON; counting is the part that goes wrong.
                "path": f"parameters.{index}",
                "name": p.get("name"),
                "amount": p.get("amount"),
                "unit": p.get("unit"),
                "formula": p.get("formula"),
                "description": _cap(p.get("description") or p.get("comment"), 300),
            }
            for index, p in enumerate((data.get("parameters") or [])[:30])
        ],
        "scenarios": [
            # Its own path, for the reason `parameters` above has one: the writer otherwise counts this
            # list, and three chapters of a mould-remover report did — "o cenário
            # {{scenarios.1.name}} quase não desloca nenhum indicador" was arrived at by counting
            # (V194). The pin makes the count survive a deletion; stating the path keeps it from being
            # off by one to begin with.
            {"path": f"scenarios.{index}", "name": s.get("name"),
             "description": _cap(s.get("description"), 300)}
            for index, s in enumerate((data.get("scenarios") or [])[:15])
        ],
        "exchange_notes": exchange_notes(data),
        "provenance": data.get("provenance"),
        # Build provenance: what was researched (to say in words where a figure comes from) and what
        # the internal review concluded (open findings are limitations material).
        "web_research": [
            {
                "question": _cap(e.get("question"), 200),
                "findings": [
                    {
                        "text": _cap(f.get("text"), 300),
                        "sources": (f.get("sources") or [])[:3],
                        # What a figure check found for it: a figure another page contradicts is no plain fact.
                        **({"check": report_sources.figure_check_brief(f["check"])} if isinstance(f.get("check"), dict) else {}),
                    }
                    for f in (e.get("findings") or [])[:5]
                ],
            }
            # A bill-of-materials check that found no new figure is an entry without findings: what
            # the research could not settle, kept for the reviewer — no researched figure to word.
            for e in [e for e in (data.get("web_research") or []) if e.get("findings")][-12:]
        ],
        "review": data.get("review") or None,
    }
    return {
        k: v
        for k, v in facts.items()
        if v not in (None, [], {})
        and (k not in SPECIALIST_FACTS or not kind or kind in SPECIALIST_FACTS[k])
    }
