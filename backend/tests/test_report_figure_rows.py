"""Which charts a report carries and what each plots — the backend's reading of the renderer's rule.

`report_figure_rows.drawn` restates `figuresFromSnapshot` (frontend, lib/report/figures.ts): the keys
it returns are the keys the document places figures by, and a chart the renderer would not draw has
no entry. The cases below are that rule's conditions, one by one.
"""
from __future__ import annotations

from prism_lca.engine import report_model as rm
from prism_lca.engine.report_figure_rows import drawn

GWP, AP = "t / gwp", "t / ap"


def _subject(label: str, gwp: float, ap: float) -> dict:
    return {"label": label, "results": [{"method_label": GWP, "score": gwp}, {"method_label": AP, "score": ap}]}


def _groups(a: float, b: float) -> list[dict]:
    return [{"key": "Production", "label": "Production", "impact": a, "share_percent": 75.0},
            {"key": "Use", "impact": b, "share_percent": 25.0}]


RESULTS = [{"method_label": GWP, "unit": "kg CO2-Eq", "score": 4.0}, {"method_label": AP, "unit": "mol H+-Eq", "score": 2.0}]
VIEW = {"method_label": GWP, "unit": "kg CO2-Eq", "groups": _groups(3.0, 1.0),
        "subjects": [{"label": "A", "groups": _groups(3.0, 1.0)}, {"label": "B", "groups": _groups(1.0, 1.0)}]}
COMPARISON = {
    "results": RESULTS,
    "subjects": [_subject("A", 4.0, 2.0), _subject("B", 2.0, 4.0)],
    "contributions": [VIEW],
    "contribution": {"unit": "kg CO2-Eq", "groups": VIEW["groups"]},
    "breakdown_dimensions": ["tag:phase"],
}
SINGLE = {**COMPARISON, "subjects": [_subject("A", 4.0, 2.0)], "contributions": [{**VIEW, "subjects": []}]}


def _report(*sections: dict, **options) -> dict:
    return {"sections": list(sections), "options": {"figures": options}}


def test_one_bar_chart_per_indicator_compares_the_variants():
    charts = drawn(_report({"id": "s1", "kind": "lcia"}), COMPARISON)
    assert charts[rm.chart_key("lcia", GWP)] == {
        "unit": "kg CO2-Eq", "columns": ["variant", "score"], "rows": [["A", "4"], ["B", "2"]],
    }
    assert rm.chart_key("lcia", AP) in charts


def test_a_single_variant_has_nothing_to_compare_and_gets_plain_group_bars():
    charts = drawn(_report({"id": "s1", "kind": "lcia"}, {"id": "s2", "kind": "summary"}), SINGLE)
    assert not any(key.startswith(("lcia:", "summary:")) for key in charts)
    identity = rm.indicator_identity("tag:phase", GWP)
    assert charts[rm.chart_key("contribution", identity)]["rows"] == [["Production", "3"], ["Use", "1"]]


def test_the_results_chapters_setting_decides_how_many_indicator_charts_there_are():
    lead = drawn(_report({"id": "s1", "kind": "lcia", "per_indicator_charts": "lead"}), COMPARISON)
    assert rm.chart_key("lcia", GWP) in lead and rm.chart_key("lcia", AP) not in lead
    none = drawn(_report({"id": "s1", "kind": "lcia", "per_indicator_charts": "none"}), COMPARISON)
    assert not any(key.startswith("lcia:") for key in none)
    # The most demanding chapter decides when a report holds two.
    both = drawn(
        _report({"id": "s1", "kind": "lcia", "per_indicator_charts": "none"}, {"id": "s2", "kind": "lcia"}),
        COMPARISON,
    )
    assert rm.chart_key("lcia", AP) in both


def test_the_comparison_figures_are_drawn_only_when_asked_for_and_scaled_per_indicator():
    assert "heatmap" not in drawn(_report(), COMPARISON)
    charts = drawn(_report(heatmap=True, radar=True), COMPARISON)
    assert charts["heatmap"]["columns"] == ["variant", GWP, AP]
    assert charts["heatmap"]["rows"] == [["A", "100.0", "50.0"], ["B", "50.0", "100.0"]]
    # A radar needs more than three axes to be a shape.
    assert "radar" not in charts


def test_a_comparison_draws_the_contribution_grouped_or_stacked_never_both():
    identity = rm.indicator_identity("tag:phase", GWP)
    grouped = drawn(_report(), COMPARISON)
    assert grouped[rm.chart_key("contribution-grouped", identity)] == {
        "unit": "kg CO2-Eq",
        "columns": ["variant", "Production", "Use", "total"],
        "rows": [["A", "3", "1", "4"], ["B", "1", "1", "2"]],
    }
    stacked = drawn(_report(stacked=True), COMPARISON)
    assert rm.chart_key("contribution-stacked", identity) in stacked
    assert rm.chart_key("contribution-grouped", identity) not in stacked


def test_an_indicator_every_contribution_chapter_hides_is_not_drawn():
    identity = rm.indicator_identity("tag:phase", GWP)
    hidden = {"id": "s1", "kind": "contribution", "hidden_indicators": [GWP]}
    assert rm.chart_key("contribution-grouped", identity) not in drawn(_report(hidden), COMPARISON)
    # A second chapter that still shows it keeps the figure.
    assert rm.chart_key("contribution-grouped", identity) in drawn(
        _report(hidden, {"id": "s2", "kind": "contribution"}), COMPARISON
    )


def test_a_chapters_own_figure_is_keyed_and_cut_like_its_drawing():
    spec = {"kind": "bar", "source": "contribution.groups", "label": "key", "value": "share_percent", "rows": 1}
    section = {"id": "s9", "kind": "prose", "figures": [spec]}
    charts = drawn(_report(section), COMPARISON)
    key = rm.section_chart_key("s9", 0, spec, GWP, "tag:phase")
    assert charts[key] == {"unit": "%", "columns": ["key", "share_percent"], "rows": [["Production", "75"]]}
    # The writer's single proposal, from before a chapter held a list, has a key of its own.
    single = drawn(_report({"id": "s9", "kind": "prose", "figure": spec}), COMPARISON)
    assert rm.section_chart_key("s9", None, spec, GWP, "tag:phase") in single
    # A source with no rows draws nothing.
    empty = {**spec, "source": "inventory.flows"}
    assert not drawn(_report({"id": "s9", "kind": "prose", "figures": [empty]}), COMPARISON).keys() & {
        rm.section_chart_key("s9", 0, empty, GWP, "tag:phase")
    }


def test_the_tornado_and_the_system_model_are_listed_when_the_report_carries_them():
    data = {
        **COMPARISON,
        "checks": {"tornado": [{"method_label": GWP, "parameters": [{"name": "mass", "low_text": "-10.0 %", "high_text": "+10.0 %"}]}]},
        "system_model": {"nodes": [{"name": "bottle", "external": False, "share": 1.0, "folded": 0},
                                   {"name": "", "external": True, "share": None, "folded": 3}]},
    }
    charts = drawn(_report({"id": "s1", "kind": "system_model"}), data)
    assert charts[rm.chart_key("tornado", GWP)]["rows"] == [["mass", "-10.0 %", "+10.0 %"]]
    assert charts["system-model"]["rows"] == [
        ["bottle", "process of the model", "100.0 %"],
        ["+ 3 further datasets", "background dataset", ""],
    ]
    assert "system-model" not in drawn(_report(), data)
