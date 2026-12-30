"""The review priority (orchestration/scoring.py): every component of P = G+H+R+A+M+D+O+X+L with its points
and reason, the light from the portfolio's thresholds, and results per kg or l without double division."""
from __future__ import annotations

import pytest

from prism_lca.orchestration import scoring

LIMITS = {"red": 60, "yellow": 25}


def points(line):
    return line["points"] if line else 0


def test_health_counts_errors_and_warnings_up_to_their_caps():
    assert points(scoring.health_points({"health": {"errors": 0, "warnings": 0}})) == 0
    assert points(scoring.health_points({"health": {"errors": 1, "warnings": 2}})) == 25 + 8
    assert points(scoring.health_points({"health": {"errors": 5, "warnings": 9}})) == 50 + 16


def test_open_review_findings_count_by_the_reviewers_grade():
    def found(*grades):
        return [{"id": f"F{i}", "finding": f"Finding {i}", "grade": g} for i, g in enumerate(grades, 1)]

    def r(*grades):
        return points(scoring.review_points({"review": {"open": found(*grades)}}))

    # A blocking finding alone reaches yellow, so its model is never among the green ones accepted together.
    assert r("blocking") == 25 == scoring.DEFAULT_THRESHOLDS["yellow"]
    assert r("blocking", "blocking", "blocking") == 50
    assert r("should_fix", "should_fix") == 4 and r(*["should_fix"] * 8) == 10
    assert r("blocking", "should_fix") == 27
    # What every model has weighs nothing, and neither does what the run settled for all of them.
    assert r("worth_a_look", "worth_a_look", "run_settings") == 0
    # A grade nobody could read is not taken for a light one, nor for a blocking one.
    assert r(None) == 2 and r("grave") == 2
    assert scoring.review_points({"review": {"findings": 9, "open": []}}) is None


def test_the_review_reason_lists_the_open_findings_heaviest_first():
    # Counted against the last review's own findings: a worker's summary may count the findings of every review
    # it ran, and the two numbers have to be told apart.
    line = scoring.review_points({"review": {"findings": 11, "open": [
        {"id": "F7", "finding": "Look", "grade": "worth_a_look"}, {"id": "F2", "finding": "Fix", "grade": "should_fix"},
        {"id": "F1", "finding": "Block", "grade": "blocking"}]}})
    assert line["detail"] == "3 of 11 findings of its last AI review left open: 1 Blocking, 1 Should fix, 1 Worth a look."
    assert [i["label"] for i in line["items"]] == ["F1 · Blocking", "F2 · Should fix", "F7 · Worth a look"]
    # Findings that weigh nothing are still there to read.
    light = scoring.review_points({"review": {"open": [{"id": "F7", "finding": "Look", "grade": "worth_a_look"}]}})
    assert light["points"] == 0 and light["items"][0]["text"] == "Look"
    assert light["detail"] == "1 finding of its last AI review left open: 1 Worth a look."


def test_the_assumption_reason_lists_each_with_its_share_weightiest_first():
    line = scoring.assumption_points([
        {"id": "A-1", "input": "parameter|||w_sles", "share": 0.26, "sourced": False, "statement": "SLES 10 %."},
        {"id": "A-2", "input": "parameter|||density", "share": 1.0, "sourced": False, "statement": "1.03 kg/l."},
        {"id": "A-3", "input": "exchange|abc|7|", "share": None, "sourced": True, "statement": "Bottle 29 g."},
        {"id": "A-4", "input": "parameter|||m_cap", "share": 0.01, "sourced": False},
    ])
    assert line["items"] == [
        {"label": "100%", "text": "density: 1.03 kg/l."},
        {"label": "share unknown", "text": "Bottle 29 g. (rests on a knowledge entry with a source)"},
        {"label": "26%", "text": "w_sles: SLES 10 %."},
        {"label": "1%", "text": "m_cap"},
    ]


def test_assumptions_weigh_by_their_inputs_share_and_count_one_input_once():
    one = [{"id": "A-1", "input": "x1", "share": 0.25, "sourced": False}]
    assert points(scoring.assumption_points(one)) == 10
    # Two assumptions on the same input count once, at the weightier one.
    twice = one + [{"id": "A-2", "input": "x1", "share": 0.25, "sourced": True}]
    assert points(scoring.assumption_points(twice)) == 10
    # Resting on a sourced entry halves the weight.
    assert points(scoring.assumption_points([{"id": "A-3", "input": "x2", "share": 0.5, "sourced": True}])) == 10
    # An unknown share counts in full (the concept's fallback), and the whole is capped at 40.
    unknown = scoring.assumption_points([{"id": "A-4", "input": "p", "share": None, "sourced": False}])
    assert unknown["points"] == 40 and "without a known share" in unknown["detail"]
    many = [{"id": f"A-{i}", "input": f"i{i}", "share": 0.4, "sourced": False} for i in range(5)]
    assert points(scoring.assumption_points(many)) == 40
    # A negative share (a credit) weighs by its size.
    assert points(scoring.assumption_points([{"id": "A-5", "input": "c", "share": -0.5, "sourced": False}])) == 20


def test_missing_quantity_deviations_and_how_the_run_went():
    assert points(scoring.quantity_points(False)) == 15 and scoring.quantity_points(True) is None
    # A gross weight alone still leaves the net amount estimated, and the reason says so instead of "no mass".
    gross = scoring.quantity_points(False, has_gross_mass=True)
    assert points(gross) == 15 and "gross weight" in gross["detail"] and "neither" not in gross["detail"]
    assert scoring.quantity_points(True, has_gross_mass=True) is None
    assert points(scoring.deviation_points({"deviations": ["a", "b", "c", "d"]})) == 15
    assert points(scoring.run_points(2, True)) == 20
    assert scoring.run_points(0, False) is None
    # A discarded copy is yellow on its own, and the line carries the worker's reason for a person to read.
    line = scoring.run_points(0, False, {"from": "Shampoo Mild model", "reason": "Six of eight inputs differ."})
    assert points(line) == scoring.DISCARDED_COPY_POINTS >= scoring.DEFAULT_THRESHOLDS["yellow"]
    assert line["detail"] == ("The worker discarded its copy of “Shampoo Mild model”, built it anew and said why: "
                              "Six of eight inputs differ.")
    assert points(scoring.run_points(1, False, {"from": "X", "reason": "r"})) == 30
    # However low the rest takes it, a discarded copy is never green: green models can be accepted all at once.
    limits = scoring.DEFAULT_THRESHOLDS
    bonus = {"signal": "within_literature", "points": -scoring.WITHIN_LITERATURE_BONUS, "detail": "b"}
    assert scoring.score([line], gate_failed=False, limits=limits, bonus=bonus)["light"] == "green"
    assert scoring.score([line], gate_failed=False, limits=limits, bonus=bonus, at_least_yellow=True)["light"] == "yellow"


@pytest.mark.parametrize(("value", "median", "expected"), [
    (1.0, 1.0, 0), (2.9, 1.0, 0), (3.0, 1.0, 0), (3.1, 1.0, 15), (3.5, 1.0, 15), (0.34, 1.0, 0), (0.32, 1.0, 15),
    (0.3, 1.0, 15), (-3.1, -1.0, 15), (11.0, 1.0, 40), (0.05, 1.0, 40),
    (-1.0, 1.0, 50), (0.0, 1.0, 50), (1.0, 0.0, 50), (-2.0, -1.0, 0), (-20.0, -1.0, 40),
])
def test_outliers_by_factor_from_the_family_median(value, median, expected):
    assert points(scoring.outlier_points(value, median, 6, "kg")) == expected


def test_the_strongest_outlier_alone_stays_below_red():
    # Another sign or a zero weighs most, yet only a failed gate turns a model red on its own.
    line = scoring.outlier_points(-1.0, 1.0, 6, "kg")
    assert scoring.score([line], gate_failed=False, limits=scoring.DEFAULT_THRESHOLDS)["light"] == "yellow"


def test_a_gross_outlier_counts_from_three_models_a_factor_of_three_from_six():
    # Two models are no family: their median is their average, and the smaller one would always look off.
    assert scoring.outlier_points(100.0, 1.0, 2, "kg") is None
    assert scoring.outlier_points(0.0, 1.0, 2, "kg") is None
    assert points(scoring.outlier_points(100.0, 1.0, 3, "kg")) == 40
    assert points(scoring.outlier_points(0.0, 1.0, 3, "kg")) == 50
    assert points(scoring.outlier_points(-1.0, 1.0, 3, "kg")) == 50
    # A factor of three can be natural in a family; it takes six models to count.
    assert scoring.outlier_points(3.5, 1.0, 5, "kg") is None
    assert points(scoring.outlier_points(3.5, 1.0, 6, "kg")) == 15


def test_near_duplicates_apart_by_more_than_thirty_percent():
    assert scoring.near_duplicate_points(1.29, 1.0, "B", "kg") is None
    line = scoring.near_duplicate_points(1.5, 1.0, "Shampoo B", "kg")
    assert line["points"] == 15 and "Shampoo B" in line["detail"]


def test_the_light_follows_the_thresholds_and_failed_gates_are_red():
    s = scoring.score([{"signal": "x", "points": 30, "detail": ""}], gate_failed=False, limits=LIMITS)
    assert (s["priority"], s["light"]) == (30, "yellow")
    s = scoring.score([None, {"signal": "x", "points": 70, "detail": ""}, {"signal": "y", "points": 70, "detail": ""}],
                      gate_failed=False, limits=LIMITS)
    assert (s["priority"], s["light"]) == (100, "red")
    s = scoring.score([], gate_failed=True, limits=LIMITS)
    assert (s["priority"], s["light"], s["reasons"][0]["signal"]) == (100, "red", "gates")
    assert scoring.score([], gate_failed=False, limits=LIMITS)["light"] == "green"


def test_thresholds_fall_back_when_they_make_no_sense():
    assert scoring.thresholds({"thresholds": {"red": 70, "yellow": 30}}) == {"red": 70, "yellow": 30}
    assert scoring.thresholds({"thresholds": {"red": 20, "yellow": 30}}) == scoring.DEFAULT_THRESHOLDS
    assert scoring.thresholds(None) == scoring.DEFAULT_THRESHOLDS


def test_per_kg_divides_a_piece_by_the_product_and_a_mass_reference_by_itself():
    bottle = {"value": 0.25, "unit": "l"}
    # A piece as sold: divided by the product's volume.
    assert scoring.per_quantity(0.5, bottle, {"amount": 1, "unit": "unit"}) == (2.0, "l")
    # A model of 1 kg of product is per kg already: never divided by the bottle again.
    assert scoring.per_quantity(3.0, bottle, {"amount": 1, "unit": "kilogram"}) == (3.0, "kg")
    assert scoring.per_quantity(0.6, None, {"amount": 250, "unit": "ml"}) == (pytest.approx(2.4), "l")
    # Nothing to divide by, or nothing sensible.
    assert scoring.per_quantity(0.5, None, {"amount": 1, "unit": "unit"}) == (None, None)
    assert scoring.per_quantity(0.5, {"value": 0, "unit": "kg"}, None) == (None, None)
    assert scoring.per_quantity(0.5, bottle, {"amount": 0, "unit": "kg"}) == (None, None)
    assert scoring.per_quantity(None, bottle, None) == (None, None)


def test_a_declared_count_is_a_basis_of_its_own_and_leaves_the_amount_estimated():
    count = {"value": 20.0, "unit": "Wl", "kind": "count"}
    assert scoring.per_quantity(0.8, count, {"amount": 1, "unit": "unit"}) == (0.04, "Wl")
    assert scoring.per_quantity(0.8, count, {"amount": 2, "unit": "piece"}) == (0.02, "Wl")
    assert scoring.per_quantity(0.8, count, {"amount": 1, "unit": "WL"}) == (0.8, "Wl")
    # A piece is the whole pack, also where the content is counted in pieces: 0.8 for a pack of 20 is 0.04 each.
    pieces = {"value": 20.0, "unit": "piece", "kind": "count"}
    assert scoring.per_quantity(0.8, pieces, {"amount": 1, "unit": "piece"}) == (0.04, "piece")
    assert scoring.per_quantity(0.8, {**pieces, "unit": "St"}, {"amount": 1, "unit": "St"}) == (0.04, "St")
    # Only a quantity marked as a count is one: an unknown unit is never taken for a basis.
    assert scoring.per_quantity(0.8, {"value": 20.0, "unit": "Wl"}, {"amount": 1, "unit": "unit"}) == (None, None)
    # A model of a mass stays per kg, whatever the data count.
    assert scoring.per_quantity(2.0, count, {"amount": 1, "unit": "kg"}) == (2.0, "kg")
    assert scoring.basis_key("WL") == scoring.basis_key("Wl")
    line = scoring.quantity_points(False, True, {"value": 20.0, "unit": "Wl"})
    assert line["points"] == 15 and "only as a count (20 Wl)" in line["detail"]
    assert scoring.quantity_points(True, False, {"value": 20.0, "unit": "Wl"}) is None


# -- C: off a reference value -------------------------------------------------------------------------------
def test_the_distance_to_a_reference_is_a_factor_to_its_nearer_end():
    assert scoring.distance(2.0, 1.0, 4.0) == (1.0, False)
    assert scoring.distance(8.0, 1.0, 4.0) == (2.0, False)
    assert scoring.distance(0.25, 1.0, 4.0) == (4.0, False)
    # Negative results compare by their amounts; a band reaching across zero measures to the end of the same sign.
    assert scoring.distance(-8.0, -4.0, -1.0) == (2.0, False)
    assert scoring.distance(5.0, -1.0, 2.0) == (2.5, False)
    assert scoring.distance(-3.0, -1.0, 2.0) == (3.0, False)
    # Zero, or another sign than every value of the reference: no factor.
    assert scoring.distance(0.0, 1.0, 4.0) == (None, True)
    assert scoring.distance(-1.0, 1.0, 4.0) == (None, True)


def test_a_range_open_on_one_side_counts_only_beyond_its_one_end():
    # At most 4: inside below it, however far; outside above it.
    assert scoring.distance_open(0.01, None, 4.0) == (1.0, False)
    assert scoring.distance_open(4.0, None, 4.0) == (1.0, False)
    assert scoring.distance_open(12.0, None, 4.0) == (3.0, False)
    # At least 2: inside above it, outside below it.
    assert scoring.distance_open(50.0, 2.0, None) == (1.0, False)
    assert scoring.distance_open(0.5, 2.0, None) == (4.0, False)
    # Keeping the bound is inside whatever the sign; beyond it, another sign or zero is a finding.
    assert scoring.distance_open(-1.0, None, 4.0) == (1.0, False)
    assert scoring.distance_open(0.0, 2.0, None) == (None, True)
    assert scoring.distance_open(-12.0, None, 4.0) == (1.0, False)
    # Negative ends compare by value: at most -4 holds -12 and not -1; at least -4 holds -1 and not -12.
    assert scoring.distance_open(-12.0, None, -4.0) == (1.0, False)
    assert scoring.distance_open(-1.0, None, -4.0) == (4.0, False)
    assert scoring.distance_open(-1.0, -4.0, None) == (1.0, False)
    assert scoring.distance_open(-12.0, -4.0, None) == (3.0, False)
    assert scoring.distance_open(8.0, 1.0, 4.0) == scoring.distance(8.0, 1.0, 4.0)
    assert scoring.reference_points("literature_one", 12.0, False) < scoring.reference_points("literature", 12.0, False)


def test_the_end_a_result_passed_is_named_by_value_not_by_size():
    from prism_lca.orchestration import reference_check

    # -30 lies below -10 – -5 (three times the size), -1 above it; positive ranges read as before.
    assert reference_check.is_above(-30.0, -10.0, -5.0) is False
    assert reference_check.is_above(-1.0, -10.0, -5.0) is True
    assert reference_check.is_above(30.0, 5.0, 10.0) is True
    assert reference_check.is_above(1.0, 5.0, 10.0) is False
    # An open range has only its one end: at most 4 is passed upwards, at least 2 downwards.
    assert reference_check.is_above(-1.0, None, -4.0) is True
    assert reference_check.is_above(1.0, 2.0, None) is False


def test_c_is_tiered_by_how_far_each_kind_of_reference_can_be_trusted():
    assert scoring.reference_points("anchor", 1.0, False) == 0
    assert scoring.reference_points("anchor", 1.2, False) == 25          # yellow on its own
    assert scoring.reference_points("supplier", 1.2, False) == 25
    assert scoring.reference_points("literature", 2.9, False) == 0       # a loose bracket: only 3× counts
    assert scoring.reference_points("literature", 3.0, False) == 15
    assert scoring.reference_points("supplier", 3.0, False) == 40
    assert scoring.reference_points("anchor", 10.0, False) == 50
    assert scoring.reference_points("literature", 12.0, False) == 30
    assert scoring.reference_points("literature", None, True) == 40


def test_o_and_c_count_once_the_larger_of_them():
    outlier = {"signal": "outlier", "points": 15, "detail": "3.2× above the family's median."}
    reference = {"signal": "reference", "points": 25, "detail": "Off its anchor."}
    kept, dropped = scoring.once(outlier, reference)
    assert kept is reference and dropped["points"] == 0 and "counted once, under its distance from its references" in dropped["detail"]
    assert scoring.once(outlier, None) == [outlier, None]
    total = scoring.score(scoring.once(outlier, reference), gate_failed=False, limits=LIMITS)
    assert total["priority"] == 25 and total["light"] == "yellow"


def test_the_literature_bonus_lowers_the_priority_but_never_takes_a_model_out_of_red():
    bonus = {"signal": "reference_bonus", "points": -5, "detail": "Inside."}
    lines = [{"signal": "health", "points": 28, "detail": "x"}]
    yellow_to_green = scoring.score(lines, gate_failed=False, limits=LIMITS, bonus=bonus)
    assert yellow_to_green["priority"] == 23 and yellow_to_green["light"] == "green"
    red = scoring.score([{"signal": "health", "points": 62, "detail": "x"}], gate_failed=False, limits=LIMITS,
                        bonus=bonus)
    assert red["priority"] == 57 and red["light"] == "red"
    assert scoring.score([], gate_failed=False, limits=LIMITS, bonus=bonus)["priority"] == 0


def test_a_supplier_value_per_litre_takes_the_products_volume_beside_its_mass():
    from prism_lca.orchestration import reference_check

    entry = {"results": {"m": {"score": 10.0, "unit": "kg CO2-Eq"}}, "signals": {"reference": {"unit": "unit", "amount": 1}},
             "quantities": {"kg": 0.26, "l": 0.25}, "quantity": {"value": 0.26, "unit": "kg"}}
    value = {"method_key": "m", "unit": "kg CO2-Eq", "per": "l", "tolerance": 2.0, "value": 40.0, "boundary": ""}
    out = reference_check._supplier(entry, value, "")
    assert out["built"] == pytest.approx(40.0) and out["per"] == "l"
    # Per kg it takes the mass, as before.
    out = reference_check._supplier(entry, dict(value, per="kg"), "")
    assert out["built"] == pytest.approx(10.0 / 0.26)


def test_a_model_of_one_counted_unit_is_not_divided_by_the_packs_count_again():
    count = {"value": 20, "unit": "Wl", "kind": "count"}
    # A model of the pack (one piece) is put per wash load; a model of 1 or 2 wash loads is already per wash load.
    assert scoring.per_quantity(4.0, count, {"unit": "unit", "amount": 1}) == (0.2, "Wl")
    assert scoring.per_quantity(0.2, count, {"unit": "Wl", "amount": 1}) == (0.2, "Wl")
    assert scoring.per_quantity(0.4, count, {"unit": "wl", "amount": 2}) == (0.2, "Wl")
    assert scoring.per_quantity(0.4, count, {"unit": "Wl", "amount": 0}) == (None, None)


def test_a_supplier_value_per_wash_load_takes_the_count_beside_the_mass():
    from prism_lca.orchestration import reference_check

    entry = {"results": {"m": {"score": 0.2, "unit": "kg CO2-Eq"}}, "signals": {"reference": {"unit": "Wl", "amount": 1}},
             "quantities": {"kg": 1.2, "count": {"value": 20, "unit": "Wl"}}, "quantity": {"value": 1.2, "unit": "kg"}}
    value = {"method_key": "m", "unit": "kg CO2-Eq", "per": "Wl", "tolerance": 2.0, "value": 0.2, "boundary": ""}
    assert reference_check._supplier(entry, value, "")["built"] == pytest.approx(0.2)


def test_the_literature_bonus_never_turns_an_open_blocking_finding_green():
    bonus = {"signal": "reference_bonus", "points": -scoring.WITHIN_LITERATURE_BONUS, "detail": "x"}
    signals = {"review": {"open": [{"id": "F1", "finding": "Zinc is missing.", "grade": "blocking"}]}}
    line = scoring.review_points(signals)
    held = scoring.score([line], gate_failed=False, limits=scoring.DEFAULT_THRESHOLDS, bonus=bonus,
                         blocking=scoring.blocking_open(signals))
    assert held["priority"] == 20 and held["light"] == "yellow"
    assert not scoring.blocking_open({"review": {"open": [{"id": "F1", "finding": "x", "grade": "should_fix"}]}})
