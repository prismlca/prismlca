"""The leading indicator: the first of a report's indicators, named to the writer and watched by the check.

The case behind this file: a summary said its figure showed "the leading indicator, climate change" while
the figure drew acidification — the writer had been offered "every variant for the leading indicator"
without being told which one that was. And once the author can choose the lead, reordering the indicators
moves every table and figure numbered by position, so a chapter pointing at one has to hear about it.
"""
from __future__ import annotations

from prism_lca.engine import report_lead
from prism_lca.engine import report_prompts as rp
from prism_lca.engine import report_staleness as rs
from prism_lca.engine.report_store import ReportStore

ACID = ["CML v4.8 2016", "acidification", "acidification (incl. fate)"]
GWP = ["CML v4.8 2016", "climate change", "GWP100"]
EUT = ["CML v4.8 2016", "eutrophication", "generic"]
ODP = ["CML v4.8 2016", "ozone layer depletion", "ODP"]


def _label(method):
    return " / ".join(method)


def _data(methods=(ACID, GWP)):
    return {
        "study": {"functional_unit": "1 bottle"},
        "results": [
            {"method": list(m), "method_label": _label(m), "score": 1.0 + i, "unit": "kg"} for i, m in enumerate(methods)
        ],
        "subjects": [
            {"label": label, "results": [{"method_label": _label(m), "score": 1.0 + i + k, "unit": "kg"}
                                         for i, m in enumerate(methods)]}
            for k, label in enumerate(("Baseline", "Light"))
        ],
        "contribution": {"groups": [{"key": "Raw materials", "label": "Raw materials", "share_percent": 70.0}]},
        "contributions": [
            {"index": i, "method_label": _label(m), "groups": [{"key": "Raw materials", "share_percent": 50.0}]}
            for i, m in enumerate(methods)
        ],
        "inventory": {"flows": [{"flow": "sulfur dioxide", "share_percent": 55.0}]},
    }


def _report(methods=(ACID, GWP), sections=()):
    return {"lang": "en", "methods": [list(m) for m in methods], "subjects": [{"label": "Baseline", "code": "abc"}],
            "sections": list(sections)}


# ---- what the writer is told ---------------------------------------------------------------------------


def test_the_caution_names_the_lead_and_only_where_there_is_a_choice():
    caution = report_lead.caution(_data())
    assert caution and "“acidification”" in caution and _label(ACID) in caution
    assert "not a finding" in caution  # the focus the author chose, not a ranking of categories
    assert report_lead.caution(_data(methods=(GWP,))) is None
    assert caution in rp.cautions(_report(), _data())


def test_the_summary_figure_is_offered_with_the_indicator_it_draws():
    """The offer that let the writer guess: it now says which indicator the figure shows."""
    summary = {"id": "s", "kind": "summary"}
    (offer,) = [r for r in rp.renders_for(summary, _report(), _data()) if r["ref"] == "{{ref:f-summary}}"]
    assert "acidification" in offer["shows"] and "climate change" not in offer["shows"]


def test_both_elementary_flow_tables_name_the_lead():
    for section in ({"id": "i", "kind": "inventory", "inventory_parts": ["flows"]}, {"id": "a", "kind": "appendix"}):
        (offer,) = [r for r in rp.renders_for(section, _report(), _data()) if r["ref"] == "{{ref:t-inventory}}"]
        assert "acidification" in offer["shows"], section


def test_a_single_contribution_view_names_its_own_indicator_not_the_lead():
    """With the lead hidden in the chapter, the one view left is climate change — naming the report's lead
    there would be the original mistake in a new place."""
    section = {"id": "c", "kind": "contribution", "hidden_indicators": [_label(ACID)]}
    offers = {r["ref"]: r["shows"] for r in rp.renders_for(section, _report(), _data())}
    assert "climate change" in offers["{{ref:f-contribution-1}}"]
    assert all("acidification" not in shows for shows in offers.values())


def test_a_chapter_figure_drawn_from_the_lead_says_so():
    section = {"id": "p", "kind": "prose", "figures": [{"kind": "bar", "source": "subjects", "caption": "x"}]}
    (offer,) = [r for r in rp.renders_for(section, _report(), _data()) if r["ref"] == "{{ref:f-section-p-0}}"]
    assert "acidification" in offer["shows"]


# ---- what a reference shows, and the check when the order moves ----------------------------------------


def test_targets_follow_position_for_numbered_and_the_lead_for_lead_bound_references():
    """Everything that shows the lead is one fact under one key; a later position keeps its label."""
    text = ("{{ref:f-summary}} {{ref:t-contribution}} {{ref:t-contribution-1}} {{ref:f-lcia-1}} {{ref:f-lcia-0}} "
            "{{ref:t-contribution-d1-hotspots-1}} {{ref:t-lcia}} {{ref:f-section-p-0}}")
    section = {"id": "p", "kind": "prose", "figures": [{"kind": "bar", "source": "hotspots"}]}
    found = report_lead.targets(text, _report(sections=[section]))
    assert found == {
        report_lead.LEAD: _label(ACID),
        "t-contribution-1": _label(GWP),
        "f-lcia-1": _label(GWP),
        "t-contribution-d1-hotspots-1": _label(GWP),
    }  # `t-lcia` shows every indicator and depends on no order


def _verdicts(text, written_under, now_under, data=None):
    data = data or _data()
    section = {"id": "s", "kind": "prose", "text": text, "bindings": {},
               "based_on": rs.components(text, {}, written_under, data)}
    return rs.verdicts(section, now_under, data)


def test_choosing_another_lead_flags_a_sentence_about_a_figure_that_now_shows_it():
    text = "{{ref:f-summary}} compares the variants on acidification."
    found = [f for f in _verdicts(text, _report(), _report(methods=(GWP, ACID))) if f["kind"] == report_lead.KIND]
    assert found and found[0]["severity"] == "review" and found[0]["target"] == report_lead.LEAD
    assert "acidification" in found[0]["message"] and "climate change" in found[0]["message"]


def test_a_numbered_reference_is_judged_by_its_own_indicator_not_by_the_lead():
    """Swapping the first two moves neither the third figure nor its sentence; bringing the first back
    after two moves leaves the lead as it was and the second figure on another indicator."""
    four = (ACID, GWP, EUT, ODP)
    third = "{{ref:f-lcia-2}} shows eutrophication."
    swapped = _report(methods=(GWP, ACID, EUT, ODP))
    assert not [f for f in _verdicts(third, _report(methods=four), swapped, _data(four)) if f["kind"] == "selection"]
    second = "{{ref:f-lcia-1}} shows climate change."
    back = _report(methods=(ACID, EUT, GWP, ODP))
    found = _verdicts(second, _report(methods=four), back, _data(four))
    assert [f for f in found if f.get("path") == "ref:f-lcia-1"], found


def test_reading_the_lead_s_breakdown_records_the_lead():
    text = "Raw materials carry {{contribution.groups.0.share_text}} of acidification."
    found = _verdicts(text, _report(), _report(methods=(GWP, ACID)))
    assert any(f["kind"] == "selection" and "leading indicator" in f["message"] for f in found), found


def test_a_caption_under_a_lead_drawn_figure_hears_about_the_new_lead():
    section = {"id": "p", "kind": "prose", "text": "", "figures": [
        {"kind": "bar", "source": "subjects", "caption": "Acidification across the variants"}]}
    captions = rs.captions_text(section)
    assert "{{ref:f-section-p-0}}" in captions
    section["caption_bindings"] = {}
    section["caption_based_on"] = rs.components(captions, {}, _report(sections=[section]), _data())
    now = _report(methods=(GWP, ACID), sections=[section])
    found = rs.caption_verdicts(section, now, _data())
    assert any(f["kind"] == report_lead.KIND for f in found), found


def test_deleting_an_earlier_figure_keeps_a_caption_s_open_warning():
    """The surviving figure is renumbered from -1 to -0; the caption's warning must not go with its label."""
    figures = [{"kind": "bar", "source": "hotspots"},
               {"kind": "bar", "source": "subjects", "caption": "Acidification across the variants"}]
    section = {"id": "p", "kind": "prose", "text": "", "figures": figures, "caption_bindings": {}}
    section["caption_based_on"] = rs.components(rs.captions_text(section), {}, _report(sections=[section]), _data())
    after = {**section, "figures": figures[1:]}
    found = rs.caption_verdicts(after, _report(methods=(GWP, ACID), sections=[after]), _data())
    assert any(f["kind"] == report_lead.KIND for f in found), found


def test_an_unordered_text_keeps_the_record_it_had():
    """No reference and no lead view: nothing new in the record, so nothing on disk changes meaning."""
    record = rs.components("The study assessed one bottle.", {}, _report(), _data())
    assert "targets" not in record and "lead_method" not in record["selection"]


# ---- a chapter stored before any of this ---------------------------------------------------------------


def test_a_legacy_record_learns_the_order_it_was_checked_under():
    text = "{{ref:t-contribution}} is the acidification split; {{ref:t-contribution-1}} the climate one."
    legacy = rs.components(text, {}, _report(), _data())
    legacy.pop("targets")
    section = {"id": "s", "kind": "contribution", "text": text, "based_on": legacy}
    patch = report_lead.backfill(section, _report())
    assert patch["based_on"]["targets"] == {report_lead.LEAD: _label(ACID), "t-contribution-1": _label(GWP)}
    assert report_lead.backfill({**section, "based_on": patch["based_on"]}, _report()) == {}


def test_a_locked_chapter_is_completed_too_and_only_by_a_reorder():
    """The lock keeps the text; completing its record changes no word and is what lets the check say
    that a figure the frozen sentence names now shows another indicator."""
    text = "{{ref:f-summary}} shows acidification."
    legacy = {"values": "x", "selection": {}}
    stored = _report(sections=[{"id": "s", "kind": "summary", "locked": True, "text": text, "based_on": legacy}])
    report_lead.complete_records(stored, {"methods": [ACID, GWP]})  # same order: nothing to complete
    assert "targets" not in stored["sections"][0]["based_on"]
    report_lead.complete_records(stored, {"methods": [GWP, ACID]})
    assert stored["sections"][0]["based_on"]["targets"] == {report_lead.LEAD: _label(ACID)}
    assert stored["sections"][0]["text"] == text


def test_a_reference_the_record_missed_is_added_and_the_noted_ones_kept():
    """A chapter's own figure added after its text was recorded: the record notes `f-lcia-1` only."""
    section = {"id": "p", "kind": "prose", "text": "{{ref:f-lcia-1}} and {{ref:f-section-p-0}}",
               "figures": [{"kind": "bar", "source": "subjects"}],
               "based_on": {"selection": {}, "targets": {"f-lcia-1": "as written"}}}
    patch = report_lead.backfill(section, _report(sections=[section]))
    assert patch["based_on"]["targets"] == {"f-lcia-1": "as written", report_lead.LEAD: _label(ACID)}


def test_captions_without_a_record_of_their_own_are_completed_in_the_shared_one():
    section = {"id": "p", "kind": "prose", "text": "The variants differ.", "based_on": {"selection": {}},
               "figures": [{"kind": "bar", "source": "subjects", "caption": "Acidification across the variants"}]}
    patch = report_lead.backfill(section, _report(sections=[section]))
    assert patch["based_on"]["targets"] == {report_lead.LEAD: _label(ACID)}
    now = _report(methods=(GWP, ACID), sections=[{**section, **patch}])
    found = rs.caption_verdicts({**section, **patch}, now, _data())
    assert any(f["kind"] == report_lead.KIND for f in found), found


def test_a_correction_elsewhere_keeps_an_open_reference_finding():
    """`keep_stale` re-stamps a chapter after a correction; a reference nobody answered keeps the
    indicator it was raised against, or the next check would find nothing wrong."""
    text = "{{ref:f-summary}} shows acidification. Other sentence."
    old = rs.components(text, {}, _report(), _data())
    now = _report(methods=(GWP, ACID))
    (finding,) = [f for f in _verdicts(text, _report(), now) if f["kind"] == report_lead.KIND]
    fresh = rs.components(text, {}, now, _data())
    assert rs.keep_stale(fresh, old, [finding])["targets"][report_lead.LEAD] == _label(ACID)


def test_reordering_through_the_api_completes_legacy_records_first(client, token, project):
    r = client.post(
        "/api/v1/report/create",
        json={"database": "tp", "name": "lead", "methods": [ACID, GWP], "sections": [{"kind": "prose"}]},
        headers=token,
    )
    assert r.status_code == 200, r.text
    report_id, section_id = r.json()["id"], r.json()["sections"][0]["id"]
    text = "{{ref:f-summary}} shows acidification."
    legacy = {"values": "x", "bands": {}, "ranks": {}, "selection": {"methods": sorted([_label(ACID), _label(GWP)])}}
    url = f"/api/v1/report/one/tp/{report_id}"
    # Stored as a chapter written before the lead was watched; the endpoint does not take a record.
    ReportStore().update_section("tp", report_id, section_id, {"text": text, "based_on": legacy})
    r = client.post(url, json={"methods": [GWP, ACID]}, headers=token)
    assert r.status_code == 200, r.text
    stored = ReportStore().get("tp", report_id)
    section = next(s for s in stored["sections"] if s["id"] == section_id)
    assert section["based_on"]["targets"] == {report_lead.LEAD: _label(ACID)}
    assert stored["methods"][0] == GWP
