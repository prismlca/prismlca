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


def test_open_review_findings_count_eight_each_at_most_24():
    found = [{"id": f"F{i}", "finding": f"Finding {i}"} for i in range(5)]
    assert points(scoring.review_points({"review": {"open": found[:2]}})) == 16
    line = scoring.review_points({"review": {"findings": 11, "open": found}})
    assert line["points"] == 24
    # Counted against the last review's own findings, and each open one listed with what it says: a worker's
    # summary may count the findings of every review it ran, and the two numbers have to be told apart.
    assert line["detail"] == "5 of 11 findings of its last AI review left open."
    assert line["items"][0] == {"label": "F0", "text": "Finding 0"} and len(line["items"]) == 5
    one = scoring.review_points({"review": {"open": found[:1]}})
    assert one["detail"] == "1 finding of its last AI review left open."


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


@pytest.mark.parametrize(("value", "median", "expected"), [
    (1.0, 1.0, 0), (2.9, 1.0, 0), (3.5, 1.0, 15), (0.3, 1.0, 15), (11.0, 1.0, 30), (0.05, 1.0, 30),
    (-1.0, 1.0, 30), (0.0, 1.0, 30),
])
def test_outliers_by_factor_from_the_family_median(value, median, expected):
    assert points(scoring.outlier_points(value, median, 8, "kg")) == expected


def test_a_small_family_has_no_outliers():
    assert scoring.outlier_points(100.0, 1.0, 7, "kg") is None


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
    # Only a quantity marked as a count is one: an unknown unit is never taken for a basis.
    assert scoring.per_quantity(0.8, {"value": 20.0, "unit": "Wl"}, {"amount": 1, "unit": "unit"}) == (None, None)
    # A model of a mass stays per kg, whatever the data count.
    assert scoring.per_quantity(2.0, count, {"amount": 1, "unit": "kg"}) == (2.0, "kg")
    assert scoring.basis_key("WL") == scoring.basis_key("Wl")
    line = scoring.quantity_points(False, True, {"value": 20.0, "unit": "Wl"})
    assert line["points"] == 15 and "only as a count (20 Wl)" in line["detail"]
    assert scoring.quantity_points(True, False, {"value": 20.0, "unit": "Wl"}) is None
