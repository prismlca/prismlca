"""What a chapter writer is shown of the breakdowns (engine/report_brief_facts).

A conclusions chapter of a five-variant report wrote that whether the order of the life-cycle phases
moves between the variants "was not checked, because the contributions by phase exist only for the
baseline". The snapshot had every variant's split; the writer's facts carried the baseline's alone.
"""
from __future__ import annotations

from prism_lca.engine.report_brief_facts import brief_facts


def _view(index: int, variants: list[tuple[str, list[tuple[str, float]]]]) -> dict:
    return {
        "index": index,
        "method_label": f"m / i{index} / x",
        "unit": "kg",
        "groups": [{"key": k, "label": k, "impact": v, "share_percent": v * 10} for k, v in variants[0][1]],
        "subjects": [
            {"label": label, "variant": label.lower(),
             "groups": [{"key": k, "label": k, "impact": v, "share_percent": v * 10, "share": v / 10} for k, v in groups]}
            for label, groups in variants
        ],
    }


def test_every_variant_split_reaches_the_writer():
    data = {
        "contributions": [
            _view(0, [("Baseline", [("Production", 6.0), ("Use", 4.0)]),
                      ("Rich formula", [("Use", 7.0), ("Production", 3.0)])]),
        ]
    }
    (view,) = brief_facts(data, "conclusions")["contributions"]
    assert [s["label"] for s in view["subjects"]] == ["Baseline", "Rich formula"]
    # Which phase leads each variant is readable from it: the order turns over in the second.
    assert [g["label"] for g in view["subjects"][1]["groups"]] == ["Use", "Production"]
    assert set(view["subjects"][1]["groups"][0]) == {"label", "share_percent"}


def test_a_single_variant_adds_nothing():
    data = {"contributions": [_view(0, [("Baseline", [("Production", 6.0), ("Use", 4.0)])])]}
    (view,) = brief_facts(data, "conclusions")["contributions"]
    assert "subjects" not in view


def test_the_splits_are_capped():
    many = [(f"V{i}", [(f"G{k}", float(10 - k)) for k in range(9)]) for i in range(11)]
    (view,) = brief_facts({"contributions": [_view(0, many)]})["contributions"]
    assert len(view["subjects"]) == 8 and all(len(s["groups"]) == 6 for s in view["subjects"])


def test_a_variant_carries_what_a_lookup_about_it_is_called_with():
    data = {"subjects": [
        {"label": "Basisfall", "code": "a1", "scenario": "", "results": []},
        {"label": "Rezeptur tensidreich", "code": "a1", "scenario": "sc-rich", "results": []},
    ]}
    baseline, rich = brief_facts(data, "conclusions")["subjects"]
    assert baseline == {"label": "Basisfall", "code": "a1", "results": []}
    assert rich["scenario"] == "sc-rich" and rich["code"] == "a1"


def test_only_the_chapters_that_compare_variants_are_shown_the_splits():
    data = {"contributions": [_view(0, [("Baseline", [("P", 6.0)]), ("Rich", [("P", 7.0)])])]}
    for kind in ("conclusions", "summary", "prose", "contribution", "lcia", "interpretation_checks"):
        assert "subjects" in brief_facts(data, kind)["contributions"][0], kind
    for kind in ("methods", "goal_scope", "inventory", "introduction", "limitations"):
        assert "subjects" not in brief_facts(data, kind)["contributions"][0], kind
