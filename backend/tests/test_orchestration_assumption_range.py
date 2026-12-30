"""The plausible range of an assumed value: what is refused, which of several ranges counts, and what it weighs."""
from __future__ import annotations

import json
import sqlite3
from itertools import permutations

import pytest

from prism_lca.orchestration import assumption_range, scoring

RANGE = {"value": 1.02, "unit": "kg/l", "low": 1.0, "high": 1.05, "range_basis": "typical of liquid soap"}


@pytest.mark.parametrize(("change", "says"), [
    ({"high": None}, "go together"),
    ({"value": None}, "give the value too"),
    ({"low": 1.05}, "below high"),
    ({"low": 1.02, "high": 1.02}, "below high"),
    ({"value": 1.2}, "outside"),
    ({"range_basis": " "}, "range_basis"),
])
def test_a_range_that_does_not_hold_together_is_refused_with_what_to_change(change, says):
    assert says in assumption_range.problem({**RANGE, **change})


def test_a_whole_range_and_none_at_all_are_fine():
    assert assumption_range.problem(RANGE) is None
    assert assumption_range.problem({"value": 1.02}) is None
    assert assumption_range.problem({}) is None


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.row_factory = sqlite3.Row
    c.execute("CREATE TABLE knowledge (id TEXT, version INTEGER)")
    c.execute("CREATE TABLE knowledge_version (knowledge_id TEXT, version INTEGER, body TEXT)")
    c.execute("INSERT INTO knowledge VALUES ('K-0001', 2)")
    for version, low, high in ((1, 0.5, 2.0), (2, 0.98, 1.04)):
        c.execute("INSERT INTO knowledge_version VALUES ('K-0001', ?, ?)",
                  (version, json.dumps({"low": low, "high": high, "unit": "kg/l"})))
    yield c
    c.close()


def test_the_wider_bounds_of_assumption_and_entry_count(conn):
    own = assumption_range.settled(conn, {**RANGE, "knowledge_id": "K-0001"}, None)
    assert (own["low"], own["high"]) == (0.98, 1.05)
    none = assumption_range.settled(conn, {"value": 1.02, "unit": "kg/l", "knowledge_id": "K-0001"}, None)
    assert (none["low"], none["high"], none["range_basis"]) == (0.98, 1.04, "the range of K-0001")


def test_an_entry_in_another_unit_or_without_the_value_says_nothing(conn):
    for body in ({"value": 1.02, "unit": "kg"}, {"value": 1.3, "unit": "kg/l"}, {"unit": "kg/l"}):
        assert "low" not in assumption_range.settled(conn, {**body, "knowledge_id": "K-0001"}, None)


def test_the_same_value_recorded_again_keeps_its_range_and_another_value_does_not(conn):
    kept = assumption_range.settled(conn, {"value": 1.02, "unit": "kg/l"}, RANGE)
    assert (kept["low"], kept["high"], kept["range_basis"]) == (1.0, 1.05, "typical of liquid soap")
    assert "low" not in assumption_range.settled(conn, {"value": 1.04, "unit": "kg/l"}, RANGE)
    assert "low" not in assumption_range.settled(conn, {"value": 1.02, "unit": "kg"}, RANGE)
    grams = assumption_range.settled(conn, {"value": 1000, "unit": "g"},
                                     {"value": 1, "unit": "kg", "low": 0.97, "high": 1.03, "range_basis": "x"})
    assert (grams["low"], grams["high"]) == (970, 1030)


def test_an_entry_is_read_at_the_version_named_and_in_the_assumptions_unit(conn):
    first = assumption_range.settled(conn, {**RANGE, "knowledge_id": "K-0001@1"}, None)
    assert (first["low"], first["high"]) == (0.5, 2.0)
    conn.execute("INSERT INTO knowledge VALUES ('K-0002', 1)")
    conn.execute("INSERT INTO knowledge_version VALUES ('K-0002', 1, ?)",
                 (json.dumps({"low": 500, "high": 1500, "unit": "g"}),))
    kilos = assumption_range.settled(conn, {"value": 1, "unit": "kg", "low": 0.99, "high": 1.01, "range_basis": "x",
                                            "knowledge_id": "K-0002"}, None)
    assert (kilos["low"], kilos["high"]) == (0.5, 1.5)


def _ranged(key: str, move: float, **extra) -> dict:
    return {"id": key, "input": f"parameter|||{key}", "share": 1.0, "sourced": False, "move": move, **extra}


def test_a_calculated_range_counts_by_what_it_moves_not_by_the_share():
    line = scoring.assumption_points([_ranged("density", 0.03, low=1.0, high=1.05, unit="kg/l", statement="1.02.")])
    assert line["points"] == 3
    assert line["items"] == [{"label": "moves it up to 3%", "text": "density: 1.02. (plausible: 1 to 1.05 kg/l)"}]
    # Three and four per cent combine to five; a source changes nothing about a range that was calculated.
    assert scoring.assumption_points([_ranged("a", 0.03), _ranged("b", 0.04, sourced=True)])["points"] == 5
    assert scoring.assumption_points([_ranged("a", 1.3)])["points"] == 40


def test_what_has_no_calculated_range_still_counts_in_full_beside_it():
    whole = {"id": "A", "input": "process|p||", "share": 0.5, "sourced": False}
    assert scoring.assumption_points([_ranged("density", 0.03), whole])["points"] == 23
    # Two assumptions on one input: the narrow range of one does not hide the other.
    same = {"id": "B", "input": "parameter|||density", "share": 1.0, "sourced": False}
    assert scoring.assumption_points([_ranged("density", 0.03), same])["points"] == 40


def test_the_order_of_assumptions_on_one_input_changes_nothing_and_a_huge_move_is_capped():
    ranged, other = _ranged("p", 0.16), _ranged("q", 0.16)
    whole = {"id": "W", "input": "parameter|||p", "share": 0.4, "sourced": False}
    assert {scoring.assumption_points(list(p))["points"] for p in permutations([ranged, whole, other])} == {32}
    assert scoring.assumption_points([_ranged("a", 1e200), _ranged("b", 1e308)])["points"] == 40


def test_near_duplicates_are_compared_only_when_packed_alike():
    bottle, pouch = {"l": 0.4, "gross_kg": 0.48}, {"l": 1.0, "gross_kg": 1.05}
    assert not scoring.packed_alike(bottle, pouch) and not scoring.packed_alike(pouch, bottle)
    assert scoring.packed_alike(bottle, {"l": 1.0, "gross_kg": 1.17})
    # Without a gross weight, or without a content in the same unit, nothing speaks against comparing them.
    assert scoring.packed_alike(bottle, {"l": 0.5}) and scoring.packed_alike(bottle, {"kg": 0.5, "gross_kg": 0.9})


@pytest.mark.parametrize("unit, to, factor", [
    ("g", "kg", 1e-3), ("g/l", "kg/l", 1e-3), ("MJ/kg", "kWh/kg", 1 / 3.6), ("%", "kg/kg", 0.01), ("-", "", 1.0),
    ("kg/piece", "kg", 1.0), ("washload", "Washload", 1.0), ("kg", "l", None), ("kg/l", "kg", None), ("kg/liter", "kg", None),
    ("mWh", "kWh", None), ("", "kg", None)])
def test_units_are_brought_together_by_what_they_measure(unit, to, factor):
    got = assumption_range._factor(unit, to)
    assert got is None if factor is None else got == pytest.approx(factor)


def test_a_density_keeps_its_range_in_another_unit():
    old = {"value": 1, "unit": "kg/l", "low": 0.97, "high": 1.03, "range_basis": "similar liquids"}
    kept = assumption_range._kept(old, {"value": 1000, "unit": "g/l"})
    assert kept["low"] == pytest.approx(970) and kept["high"] == pytest.approx(1030)
