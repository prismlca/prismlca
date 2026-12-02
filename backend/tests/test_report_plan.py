"""The document plan tells each writer which chapter tells which finding, and how to read a small difference.

A report told its phase shares in five chapters and its scenario spreads in six: the plan settled the
framing facts once, but not the findings, and the interpretation chapter was not in it at all. And a
4 % gap came out as "not distinguishable from the baseline" because the threshold rule said "comparable,
no preference". Both are wording handed to a model; these tests hold what reaches it.
"""
from __future__ import annotations

from prism_lca.engine import report_claims, report_plan, report_prompts

PHASES = "which phases, processes and emissions carry each indicator"
SPREAD = "how far the variants spread, and on which assumption"
WHY = "why the leading contributors lead, and how the results compare with published studies"


def _report(*kinds: str, **extra) -> dict:
    sections = [{"id": f"s{i}", "kind": k, "order": i, **extra.get(k, {})} for i, k in enumerate(kinds)]
    return {"lang": "en", "sections": sections}


def test_each_finding_points_at_the_chapter_that_tells_it():
    report = _report("goal_scope", "lcia", "contribution", "interpretation_checks", "limitations", "prose",
                     "conclusions")
    told = report_plan.document_plan(report["sections"][1], report, "en")["told_elsewhere"]
    assert told[PHASES] == "Contribution analysis"
    assert told[SPREAD] == told["data quality — generic figures, proxies, geography"]
    assert told["what the study cannot support"]
    assert told[WHY]


def test_a_chapter_is_never_pointed_at_itself():
    report = _report("lcia", "contribution", "prose")
    told = report_plan.document_plan(report["sections"][1], report, "en")["told_elsewhere"]
    assert PHASES not in told and WHY in told
    interpretation = report_plan.document_plan(report["sections"][2], report, "en")["told_elsewhere"]
    assert WHY not in interpretation and PHASES in interpretation


def test_without_its_home_a_finding_is_left_to_whoever_needs_it():
    """The counter-case: a report without a contribution analysis gives the breakdown to nobody, so the
    results chapter is free to carry it."""
    report = _report("goal_scope", "lcia", "conclusions")
    assert report_plan.document_plan(report["sections"][1], report, "en")["told_elsewhere"] == {}


def test_a_second_contribution_analysis_tells_its_own_breakdown():
    """A second contribution chapter splits by another dimension (location, then life-cycle phase): neither
    is pointed at the other for its own breakdown, and every other chapter is pointed at both."""
    report = _report("lcia", "contribution", "contribution")
    report["sections"][2]["title"] = "Contribution by phase"
    assert PHASES not in report_plan.document_plan(report["sections"][1], report, "en")["told_elsewhere"]
    assert PHASES not in report_plan.document_plan(report["sections"][2], report, "en")["told_elsewhere"]
    lcia = report_plan.document_plan(report["sections"][0], report, "en")["told_elsewhere"]
    assert lcia[PHASES] == "Contribution analysis, Contribution by phase"


def test_the_interpretation_is_in_the_plan_and_a_chapter_with_its_own_prompt_is_not():
    standard = _report("lcia", "prose")
    chapters = report_plan.document_plan(standard["sections"][0], standard, "en")["chapters"]
    assert any(c["covers"].startswith("why the results come out as they do") for c in chapters)
    own = _report("lcia", "prose", prose={"prompt_override": "Write about the packaging market."})
    plan = report_plan.document_plan(own["sections"][0], own, "en")
    assert len(plan["chapters"]) == 1 and WHY not in plan["told_elsewhere"]


def test_the_brief_hands_the_writer_the_findings_plan():
    report = _report("lcia", "contribution")
    brief = report_prompts.build_brief(report["sections"][0], report, {"study": {"functional_unit": "1 bottle"}})
    assert brief["document_plan"]["told_elsewhere"][PHASES] == "Contribution analysis"


# --- a difference below the threshold is named, not denied -------------------------------------------


def test_the_caution_says_read_with_care_and_never_no_difference():
    data = {"subjects": [{"results": [{"score": 1.0}]}, {"results": [{"score": 1.04}]}]}
    caution = next(c for c in report_prompts.cautions({"lang": "en", "options": {}}, data) if "5 %" in c)
    assert "interpreted with caution" in caution and "never write that there is no difference" in caution
    assert "comparable" not in caution and "not evidence of a difference" not in caution
    # A scenario that leaves an indicator unchanged is equal on it, and saying so is not a denial.
    assert "identical results are equal" in caution
    invariants = report_prompts.build_brief({"id": "s", "kind": "lcia"}, {"lang": "en", "sections": []}, {})[
        "invariants"
    ]
    assert "Two identical results are equal" in invariants


def test_the_gate_keeps_the_difference_and_asks_for_the_caution():
    data = {"subjects": [{"results": [{"score": 100.0}]}, {"results": [{"score": 102.0}]}]}
    found = report_claims.check_claims(
        "{{subjects.1.results.0.score}} is higher than {{subjects.0.results.0.score}}.", data, "en"
    )
    detail = next(f["detail"] for f in found if f["kind"] == "weak_difference")
    assert "The difference may stand" in detail and "interpreted with caution" in detail
    assert "say the two are comparable" not in detail
