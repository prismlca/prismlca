"""What each chart of a report plots — the rows behind the drawing, for a reader who cannot see it.

The charts are drawn in the app's window from the report's data (`lib/report/figures.ts`,
`figuresFromSnapshot`); the backend places them by key and never draws. This module restates which
charts that code draws and which rows of the data each one shows: the same sources, the same
conditions for drawing a chart at all, the same keys (`report_model.chart_key`,
`report_model.section_chart_key`). It is a second reading of one rule, so a change to what a chart
draws belongs in both places — `tests/test_report_figure_rows.py` pins the keys and conditions.

Every chart comes out in one shape, `{"unit", "columns", "rows"}`, with the numbers set the way the
document prints them. A chart that would not be drawn has no entry: with a single variant there is no
comparison chart, and a figure nobody draws is not in the document.
"""
from __future__ import annotations

import math
from typing import Any

from prism_lca.engine import report_indicator_names as rn
from prism_lca.engine import report_model as rm
from prism_lca.engine.report_i18n import fmt_number
from prism_lca.engine.report_tokens import lookup

#: Rows a chapter's own figure shows when its spec leaves the count out — the renderer's default.
_SECTION_DEFAULT_ROWS = 15


def _num(value: Any, lang: str) -> str:
    return fmt_number(float(value), lang) if isinstance(value, (int, float)) and not isinstance(value, bool) else ""


def _score(subject: dict[str, Any], method_label: str) -> float:
    hit = next((r for r in subject.get("results") or [] if r.get("method_label") == method_label), None)
    return float((hit or {}).get("score") or 0)


def _per_variant(subjects: list[dict], method_label: str, unit: str, lang: str) -> dict[str, Any]:
    """One bar per variant for one indicator."""
    return {
        "unit": unit,
        "columns": ["variant", "score"],
        "rows": [[str(s.get("label") or ""), _num(_score(s, method_label), lang)] for s in subjects],
    }


def _relative_matrix(data: dict[str, Any], indicators: list[str], lang: str) -> dict[str, Any]:
    """Variants × indicators, each indicator scaled to its largest absolute score — what the heatmap's
    cells and the radar's axes carry (`normalised` in lib/charts/reportFigures.ts), headed by the names
    the chart prints."""
    subjects = data.get("subjects") or []
    maxes = [max([abs(_score(s, label)) for s in subjects] + [0.0]) or 1.0 for label in indicators]
    return {
        "unit": "% of the largest score per indicator",
        "columns": ["variant", *[rn.name(data, label) for label in indicators]],
        "rows": [
            [
                str(s.get("label") or ""),
                *[
                    # Rounded half up, as the renderer's `Math.round` does — Python's `round` goes to even.
                    fmt_number(math.floor(_score(s, label) / maxes[i] * 1000 + 0.5) / 10, lang, digits=1)
                    for i, label in enumerate(indicators)
                ],
            ]
            for s in subjects
        ],
    }


def _phases(per_subject: list[dict]) -> list[tuple[str, str]]:
    """The groups the variants' breakdowns name, in first-seen order: `(key, printed name)`."""
    out: list[tuple[str, str]] = []
    for subject in per_subject:
        for group in subject.get("groups") or []:
            key = str(group.get("key") or "")
            if not any(k == key for k, _ in out):
                out.append((key, str(group.get("label") or key)))
    return out


def _variants_by_group(per_subject: list[dict], unit: str, lang: str, *, total: bool) -> dict[str, Any]:
    """One row per variant, one column per group — the stacked and the grouped contribution chart.
    The grouped one adds the sum of its bars as a last group."""
    phases = _phases(per_subject)
    rows = []
    for subject in per_subject:
        by_key = {str(g.get("key") or ""): float(g.get("impact") or 0) for g in subject.get("groups") or []}
        cells = [_num(by_key[key], lang) if key in by_key else "" for key, _ in phases]
        if total:
            cells.append(_num(sum(by_key.values()), lang))
        rows.append([str(subject.get("label") or ""), *cells])
    return {
        "unit": unit,
        "columns": ["variant", *[name for _, name in phases], *(["total"] if total else [])],
        "rows": rows,
    }


def _groups(view: dict[str, Any], unit: str, lang: str) -> dict[str, Any]:
    return {
        "unit": unit,
        "columns": ["group", "impact"],
        "rows": [
            [str(g.get("label") or g.get("key") or ""), _num(g.get("impact") or 0, lang)]
            for g in view.get("groups") or []
        ],
    }


def _contribution_chart(
    view: dict[str, Any], identity: str, stacked: bool, lang: str
) -> tuple[str, dict[str, Any]] | None:
    """The one contribution chart an indicator gets: stacked or grouped across variants, plain bars for one."""
    per_subject = list(view.get("subjects") or [])
    unit = str(view.get("unit") or "")
    if stacked and len(per_subject) > 1:
        if not _phases(per_subject):
            return None
        return rm.chart_key("contribution-stacked", identity), _variants_by_group(per_subject, unit, lang, total=False)
    if len(per_subject) > 1:
        return rm.chart_key("contribution-grouped", identity), _variants_by_group(per_subject, unit, lang, total=True)
    if view.get("groups"):
        return rm.chart_key("contribution", identity), _groups(view, unit, lang)
    return None


def _hidden_everywhere(sections: list[dict]) -> set[str]:
    """Indicators EVERY contribution chapter leaves out — only those are not drawn."""
    lists = [
        {str(x) for x in (s.get("hidden_indicators") or [])} for s in sections if s.get("kind") == "contribution"
    ]
    return set.intersection(*lists) if lists else set()


def _per_indicator_setting(sections: list[dict]) -> str:
    """How many per-indicator charts the most demanding results chapter wants: all, lead or none."""
    settings = [str(s.get("per_indicator_charts") or "all") for s in sections if s.get("kind") == "lcia"]
    for wanted in ("all", "lead"):
        if wanted in settings:
            return wanted
    return "none" if settings else "all"


def _own_figure(
    spec: dict[str, Any], data: dict[str, Any], lead_views: list[dict], lang: str
) -> dict[str, Any] | None:
    """A chapter's own figure, from its spec — None where the renderer draws nothing."""
    results = data.get("results") or []
    subjects = data.get("subjects") or []
    indicators = [str(r.get("method_label") or "") for r in results]
    kind = str(spec.get("kind") or "")
    if kind in ("heatmap", "radar"):
        if len(subjects) < 2 or not indicators or (kind == "radar" and len(indicators) <= 3):
            return None
        return _relative_matrix(data, indicators, lang)
    source = str(spec.get("source") or "")
    if source == "subjects":
        if not results or not subjects:
            return None
        lead = results[0]
        return _per_variant(subjects, str(lead.get("method_label") or ""), str(lead.get("unit") or ""), lang)
    rows = lookup(source, data) if source else None
    limit = spec.get("rows")
    shown = list(rows or [])[: _SECTION_DEFAULT_ROWS if limit is None else int(limit)]
    if not shown:
        return None
    value = str(spec.get("value") or "")
    unit = "%" if value == "share_percent" else str((data.get("contribution") or {}).get("unit") or "")
    per_subject = list((lead_views[0] if lead_views else {}).get("subjects") or [])
    if spec.get("stacked") and source == "contribution.groups" and value != "share_percent" and len(per_subject) > 1:
        return _variants_by_group(per_subject, unit, lang, total=False)
    label = str(spec.get("label") or "")
    return {
        "unit": unit,
        "columns": [label or "label", value or "value"],
        "rows": [[str(r.get(label) or ""), _num(r.get(value) or 0, lang)] for r in shown if isinstance(r, dict)],
    }


def drawn(report: dict[str, Any], data: dict[str, Any], lang: str = "en") -> dict[str, dict[str, Any]]:
    """Every chart the document carries, by key, with the rows it plots."""
    out: dict[str, dict[str, Any]] = {}
    sections = list(report.get("sections") or [])
    results = list(data.get("results") or [])
    subjects = list(data.get("subjects") or [])
    indicators = [str(r.get("method_label") or "") for r in results]

    per_indicator = _per_indicator_setting(sections)
    if len(subjects) > 1 and per_indicator != "none":
        for index, result in enumerate(results):
            if per_indicator == "lead" and index > 0:
                continue
            label = str(result.get("method_label") or "")
            out[rm.chart_key("lcia", label)] = _per_variant(subjects, label, str(result.get("unit") or ""), lang)

    wanted = (report.get("options") or {}).get("figures") or {}
    if len(subjects) > 1 and indicators:
        if wanted.get("heatmap"):
            out["heatmap"] = _relative_matrix(data, indicators, lang)
        if wanted.get("radar") and len(indicators) > 3:
            out["radar"] = _relative_matrix(data, indicators, lang)

    for block in (data.get("checks") or {}).get("tornado") or []:
        parameters = block.get("parameters") or []
        if not parameters:
            continue
        out[rm.chart_key("tornado", str(block.get("method_label") or ""))] = {
            "unit": "change of the result, parameter lowered / raised",
            "columns": ["parameter", "lowered", "raised"],
            "rows": [
                [str(p.get("name") or ""), str(p.get("low_text") or ""), str(p.get("high_text") or "")]
                for p in parameters
            ],
        }

    dims = [str(d) for d in data.get("breakdown_dimensions") or []]
    views = list(data.get("contributions") or [])
    if not views:
        # A snapshot from before per-indicator breakdowns: the one it has, with no method path in its key.
        legacy = data.get("contribution") or {}
        views = [
            {
                "method_label": "",
                "unit": legacy.get("unit") or "",
                "groups": legacy.get("groups") or [],
                "subjects": data.get("contribution_subjects") or [],
            }
        ]
    hidden = _hidden_everywhere(sections)
    stacked = bool(wanted.get("stacked"))
    by_dimension = data.get("contributions_by_dimension") or {}
    for dimension, dimension_views in [(dims[0] if dims else "", views)] + [
        (dim, list(by_dimension.get(dim) or [])) for dim in dims[1:]
    ]:
        for view in dimension_views:
            label = str(view.get("method_label") or "")
            if label and label in hidden:
                continue
            chart = _contribution_chart(view, rm.indicator_identity(dimension, label), stacked, lang)
            if chart:
                out[chart[0]] = chart[1]

    if len(subjects) > 1 and results and any(s.get("kind") == "summary" for s in sections):
        lead = results[0]
        label = str(lead.get("method_label") or "")
        out[rm.chart_key("summary", label)] = _per_variant(subjects, label, str(lead.get("unit") or ""), lang)

    lead_label = indicators[0] if indicators else ""
    for section in sections:
        specs = list(section.get("figures") or []) or ([section["figure"]] if section.get("figure") else [])
        single = not section.get("figures")
        for i, spec in enumerate(specs):
            if not isinstance(spec, dict):
                continue
            rows = _own_figure(spec, data, views, lang)
            if rows is None:
                continue
            key = rm.section_chart_key(
                str(section.get("id") or ""), None if single else i, spec, lead_label, dims[0] if dims else ""
            )
            out[key] = rows

    model = data.get("system_model") or {}
    if any(s.get("kind") == "system_model" for s in sections) and model.get("nodes"):
        out["system-model"] = {
            "unit": "",
            "columns": ["box", "what it is", "share of the result"],
            "rows": [
                [
                    str(n.get("name") or "") if not n.get("folded") else f"+ {n.get('folded')} further datasets",
                    "background dataset" if n.get("external") else "process of the model",
                    f"{fmt_number(float(n['share']) * 100.0, lang, digits=1)} %"
                    if isinstance(n.get("share"), (int, float))
                    else "",
                ]
                for n in model.get("nodes") or []
            ],
        }
    return out


__all__ = ["drawn"]
