"""A variant named in words as the highest or the lowest, after the ranking has changed hands."""
from __future__ import annotations

from prism_lca.engine import report_data
from prism_lca.engine import report_staleness as rs
from prism_lca.engine import report_variant_ends as rve

AP = "CML v4.8 2016 / acidification / acidification (incl. fate, average Europe total, A&B)"
GWP = "CML v4.8 2016 / climate change / global warming potential (GWP100)"
METHODS = (AP, GWP)

RICH, SPARSE, HEAVY, BASE, WATER = (
    "Rezeptur tensidreich", "Rezeptur tensidarm", "Verpackung schwer", "Basisfall", "Abwasser nur Füllvolumen",
)

#: As written: the rich recipe is highest on both indicators, wastewater for the filling volume lowest.
BEFORE = {BASE: (1.6, 0.46), WATER: (1.3, 0.38), RICH: (1.9, 0.54), SPARSE: (1.4, 0.42), HEAVY: (1.7, 0.50)}
#: After the baseline's surfactant share went up: the heavy pack leads, the sparse recipe is lowest.
AFTER = {BASE: (1.85, 0.53), WATER: (1.5, 0.45), RICH: (1.9, 0.54), SPARSE: (1.4, 0.42), HEAVY: (2.0, 0.58)}

SUMMARY = (
    "Beim Klimawandel spannen die Varianten ein weites Band auf. "
    'Den höchsten Wert liefert die Variante "Rezeptur tensidreich", den niedrigsten "Abwasser nur Füllvolumen".'
)
CLAIM = SUMMARY.split(". ", 1)[1]


def _data(scores):
    """A comparison snapshot: the variants in report order, and each indicator's ranking of them."""
    subjects = []
    for index, (label, values) in enumerate(scores.items()):
        scenario = None if index == 0 else f"s{index}"
        subjects.append(
            {
                "label": label,
                "code": "p",
                "scenario": scenario,
                "variant": report_data.variant_key("p", scenario),
                "results": [{"method_label": m, "score": v, "unit": "u"} for m, v in zip(METHODS, values, strict=True)],
            }
        )
    results = []
    for method in METHODS:
        row = {"method_label": method, "score": 0.0, "unit": "u"}
        row["subjects_by_score"] = report_data.subjects_by_score(subjects, method)
        results.append(row)
    return {
        "study": {"functional_unit": "1 Flasche"},
        "activity": {"name": "Lebenszyklus", "code": "p", "database": "shampoo"},
        "amount": 1.0,
        "subjects": subjects,
        "results": results,
    }


def _report(lang="de"):
    return {
        "methods": [m.split(" / ") for m in METHODS],
        "subjects": [{"label": label, "code": "p"} for label in BEFORE],
        "amount": 1.0,
        "aggregate_by": "",
        "lang": lang,
    }


def _section(text, bindings=None, data=None, report=None, based_on=None):
    bindings = bindings or {}
    record = based_on if based_on is not None else rs.components(
        text, bindings, report or _report(), data if data is not None else _data(BEFORE)
    )
    return {"id": "s1", "kind": "summary", "text": text, "bindings": bindings, "based_on": record}


def _found(section, data=None, report=None):
    found = rs.verdicts(section, report or _report(), data if data is not None else _data(AFTER))
    return [f for f in found if f["kind"] == rve.KIND]


def test_the_typed_highest_and_lowest_are_flagged_once_both_ends_change_hands():
    """The case from the practice run: the summary named both ends in words, the parameter change moved
    both, and the chapter said "the numbers moved; the text stays valid"."""
    section = _section(SUMMARY)
    (found,) = _found(section)
    assert found["severity"] == "review"
    assert found["sentence"] == CLAIM
    assert "the highest variant is now Verpackung schwer, not Rezeptur tensidreich, in every indicator" in found[
        "message"
    ]
    assert "the lowest variant is now Rezeptur tensidarm, not Abwasser nur Füllvolumen, in every indicator" in found[
        "message"
    ]
    # The way out for a word about something else: without it a correction model rewrote such a sentence.
    assert found["message"].endswith("the sentence makes no such claim and needs no edit.")
    assert rs.worst(rs.verdicts(section, _report(), _data(AFTER))) == "review"


def test_the_record_keeps_both_ends_per_indicator_by_method_label():
    ends = rs.components(SUMMARY, {}, _report(), _data(BEFORE))[rve.FIELD]
    assert set(ends) == set(METHODS)
    assert ends[GWP]["first"]["@name"] == RICH and ends[GWP]["last"]["@name"] == WATER


def test_a_report_without_a_comparison_records_nothing_of_it():
    data = _data({BASE: (1.6, 0.46)})
    for row in data["results"]:
        row.pop("subjects_by_score", None)
    assert rve.FIELD not in rs.components(SUMMARY, {}, _report(), data)


def test_nothing_is_said_while_the_ends_hold():
    """Numbers move on every recompute; only a place changing hands says anything about "the highest"."""
    moved = {label: (ap * 1.1, gwp * 1.1) for label, (ap, gwp) in BEFORE.items()}
    assert _found(_section(SUMMARY), data=_data(moved)) == []


def test_a_variant_that_lost_one_indicator_is_flagged_for_that_one():
    """The record sees what today's data alone cannot: the rich recipe still leads acidification."""
    partial = dict(BEFORE, **{HEAVY: (1.7, 0.58)})
    text = 'Den höchsten Wert liefert die Variante "Rezeptur tensidreich".'
    (found,) = _found(_section(text), data=_data(partial))
    assert "the highest variant is now Verpackung schwer, not Rezeptur tensidreich, in climate change" in found[
        "message"
    ]
    assert "acidification" not in found["message"]


def test_a_sentence_naming_a_variant_without_an_end_word_is_left_alone():
    text = 'Die Variante "Rezeptur tensidreich" liegt über dem Basisfall.'
    assert _found(_section(text)) == []


def test_only_the_end_the_words_claim_is_watched():
    """'höchsten' asks about the top; the wastewater variant losing the bottom does not touch it."""
    text = 'Den höchsten Wert liefert "Verpackung schwer", knapp vor "Abwasser nur Füllvolumen".'
    later = dict(BEFORE, **{HEAVY: (2.0, 0.6), WATER: (1.45, 0.43)})
    assert _found(_section(text, data=_data(dict(BEFORE, **{HEAVY: (2.0, 0.6)}))), data=_data(later)) == []


def test_an_ordinal_disarms_the_claim_as_it_does_at_write_time():
    text = 'Den zweithöchsten Wert liefert "Rezeptur tensidreich".'
    assert _found(_section(text)) == []


def test_a_lower_bound_named_in_words_is_the_same_claim():
    text = 'Das Szenario "Abwasser nur Füllvolumen" bildet die Untergrenze.'
    (found,) = _found(_section(text))
    assert "the lowest variant is now Rezeptur tensidarm, not Abwasser nur Füllvolumen" in found["message"]


def test_a_variant_named_through_its_subjects_placeholder_is_watched_through_the_pin():
    """`{{subjects.2.label}}` prints the variant the pin names — and claims nothing the ranks check sees."""
    text = "Den höchsten Wert liefert die Variante {{subjects.2.label}}."
    bindings = {"subjects.2": {"variant": report_data.variant_key("p", "s2")}}
    (found,) = _found(_section(text, bindings))
    assert "not Rezeptur tensidreich" in found["message"]


def test_a_sentence_citing_the_ranking_is_left_to_the_ranks_check():
    """No second report of one sentence: a cited `subjects_by_score` member has its rank pinned."""
    text = 'Den höchsten Wert liefert "Rezeptur tensidreich" mit {{results.1.subjects_by_score.0.score}}.'
    bindings = {
        "results.1": {"method_label": GWP},
        "results.1.subjects_by_score.0": {"variant": report_data.variant_key("p", "s2")},
    }
    section = _section(text, bindings)
    assert _found(section) == []
    assert any(f["kind"] == "ranks" for f in rs.verdicts(section, _report(), _data(AFTER)))


def test_a_french_comparative_is_not_a_claim_to_the_bottom():
    report = _report(lang="fr")
    compare = "La variante « Rezeptur tensidarm » est plus faible que la référence."
    assert _found(_section(compare, report=report), report=report) == []
    claim = "La valeur la plus faible est celle de la variante « Abwasser nur Füllvolumen »."
    (found,) = _found(_section(claim, report=report), report=report)
    assert "not Abwasser nur Füllvolumen" in found["message"]


def test_a_record_from_before_the_field_is_judged_against_today_alone():
    """Every report on disk today: no ends recorded. A named variant leading nothing is false whichever
    indicator the sentence meant; one still leading somewhere might be right, so it stays unflagged."""
    record = rs.components(SUMMARY, {}, _report(), _data(BEFORE))
    record.pop(rve.FIELD)
    (found,) = _found(_section(SUMMARY, based_on=record))
    assert "not Rezeptur tensidreich, in every indicator" in found["message"]
    still_leads = dict(BEFORE, **{HEAVY: (1.7, 0.58)})
    text = 'Den höchsten Wert liefert die Variante "Rezeptur tensidreich".'
    old = rs.components(text, {}, _report(), _data(BEFORE))
    old.pop(rve.FIELD)
    assert _found(_section(text, based_on=old), data=_data(still_leads)) == []


def test_an_unanswered_finding_keeps_the_old_ends_through_a_correction():
    """A correction re-stamps the chapter; the ends must keep saying who held the place, or the finding
    is buried while the sentence still stands."""
    section = _section(SUMMARY)
    findings = _found(section)
    fresh = rs.components(SUMMARY, {}, _report(), _data(AFTER))
    kept = rs.keep_stale(fresh, section["based_on"], findings)
    assert kept[rve.FIELD][GWP]["first"]["@name"] == RICH
    assert _found({**section, "based_on": kept}) != []
    # Accepting the chapter as it is re-stamps it with today's ends, and the finding is gone.
    assert _found({**section, "based_on": fresh}) == []


def test_a_correction_naming_the_new_holders_answers_the_finding():
    section = _section(SUMMARY)
    findings = _found(section)
    fixed = SUMMARY.replace("Rezeptur tensidreich", HEAVY).replace("Abwasser nur Füllvolumen", SPARSE)
    assert rs.unresolved_after(findings, fixed, {}, _report(), _data(AFTER)) == []
    assert rs.unresolved_after(findings, SUMMARY, {}, _report(), _data(AFTER)) == findings


def test_a_correction_that_keeps_the_old_leader_as_runner_up_answers_the_finding():
    """The top belongs to the variant in the word's own clause: the old leader named after the comma is
    the runner-up, and a sentence put right must not stay condemned over it."""
    section = _section(SUMMARY)
    findings = _found(section)
    fixed = SUMMARY.replace(
        CLAIM, 'Den höchsten Wert liefert "Verpackung schwer", knapp vor "Rezeptur tensidreich"; '
               'den niedrigsten "Rezeptur tensidarm".'
    )
    assert rs.unresolved_after(findings, fixed, {}, _report(), _data(AFTER)) == []


def test_each_end_word_belongs_to_the_variant_in_its_own_clause():
    """'X is the highest, Y the lowest': the nearest name to "highest" would be Y, two characters away."""
    report = _report(lang="en")
    text = "Rezeptur tensidreich is the highest, Abwasser nur Füllvolumen the lowest."
    (found,) = _found(_section(text, report=report), report=report)
    assert "the highest variant is now Verpackung schwer, not Rezeptur tensidreich" in found["message"]
    assert "the lowest variant is now Rezeptur tensidarm, not Abwasser nur Füllvolumen" in found["message"]


def test_a_variant_spoken_for_in_its_own_clause_is_not_lent_to_another_end_word():
    """From the practice run's conclusions: the upper bound is the baseline value's, in words that are no
    label; the wastewater variant is the lower bound's and only that."""
    text = (
        'Der Basiswert liegt dadurch eher an der Obergrenze, und das Szenario "Abwasser nur Füllvolumen" '
        "zeigt die Untergrenze."
    )
    (found,) = _found(_section(text))
    assert "the lowest variant is now Rezeptur tensidarm, not Abwasser nur Füllvolumen" in found["message"]
    assert "highest" not in found["message"].split(" and ", 1)[1]


def test_a_word_whose_clause_names_no_variant_borrows_the_nearest_one():
    text = 'Am höchsten liegt beim Klimawandel, wie erwartet, die Variante "Rezeptur tensidreich".'
    (found,) = _found(_section(text))
    assert "the highest variant is now Verpackung schwer, not Rezeptur tensidreich" in found["message"]


def test_a_label_inside_a_longer_label_is_not_named_as_well():
    """'Verpackung' sits inside 'Verpackung schwer': the sentence names the heavy pack, and only it. Read
    as naming the plain pack too, its loss of the top would condemn a sentence that is true today."""
    before = {**BEFORE, "Verpackung": (2.5, 0.70)}
    after = {**AFTER, "Verpackung": (1.0, 0.30)}
    text = 'Den höchsten Wert liefert "Verpackung schwer".'
    assert _found(_section(text, data=_data(before)), data=_data(after)) == []


def test_two_legacy_claims_do_not_overwrite_each_other_through_a_correction():
    """On a record from before the field, each finding carries what its sentence claims. Merged into one
    record, the second claim overwrote the first, and the first sentence went unflagged while false."""
    text = 'Den höchsten Wert liefert "Basisfall". Am höchsten liegt "Abwasser nur Füllvolumen".'
    old = rs.components(text, {}, _report(), _data(BEFORE))
    old.pop(rve.FIELD)
    section = _section(text, based_on=old)
    findings = _found(section)
    assert len(findings) == 2 and all(f.get("afresh") for f in findings)
    fresh = rs.components(text, {}, _report(), _data(AFTER))
    kept = rs.keep_stale(fresh, old, findings)
    assert rve.FIELD not in kept
    assert len(_found({**section, "based_on": kept})) == 2
    # One of the two put right: the other is still judged, and still flagged.
    fixed = text.replace("Abwasser nur Füllvolumen", HEAVY)
    left = rs.unresolved_after(findings, fixed, {}, _report(), _data(AFTER))
    after = rs.keep_stale(rs.components(fixed, {}, _report(), _data(AFTER)), old, left)
    (still,) = _found({**section, "text": fixed, "based_on": after})
    assert still["sentence"] == 'Den höchsten Wert liefert "Basisfall".'


def test_an_english_sentence_naming_its_indicator_is_judged_on_that_indicator():
    """The rich recipe lost climate change and kept acidification: a sentence about acidification is true."""
    report = _report(lang="en")
    partial = dict(BEFORE, **{HEAVY: (1.7, 0.58)})
    text = "Rezeptur tensidreich has the highest acidification result."
    assert _found(_section(text, report=report), data=_data(partial), report=report) == []
    other = "Rezeptur tensidreich has the highest climate change result."
    assert len(_found(_section(other, report=report), data=_data(partial), report=report)) == 1


def test_a_denied_or_hedged_end_word_is_no_claim():
    for text in (
        'Die Variante "Rezeptur tensidreich" liefert nicht mehr den höchsten Wert.',
        'Den höchsten Wert liefert nicht mehr "Rezeptur tensidreich".',
        'Die Variante "Rezeptur tensidreich" bleibt einer der höchsten Werte.',
    ):
        assert _found(_section(text)) == [], text


def test_a_correction_into_a_denial_answers_the_finding():
    text = 'Den höchsten Wert liefert die Variante "Rezeptur tensidreich".'
    findings = _found(_section(text))
    fixed = 'Den höchsten Wert liefert nicht mehr die Variante "Rezeptur tensidreich".'
    assert rs.unresolved_after(findings, fixed, {}, _report(), _data(AFTER)) == []


def test_the_runner_up_in_the_same_clause_does_not_take_the_word():
    """'Y liefert den höchsten Wert vor X': the word is Y's, the nearest variant in its clause."""
    text = 'Den höchsten Wert liefert die Variante "Rezeptur tensidreich".'
    findings = _found(_section(text))
    fixed = 'Den höchsten Wert liefert die Variante "Verpackung schwer" vor "Rezeptur tensidreich".'
    assert rs.unresolved_after(findings, fixed, {}, _report(), _data(AFTER)) == []
