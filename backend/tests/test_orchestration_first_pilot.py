"""The first pilot of a family (orchestration/pilots.py ``plan_roles``) and how many pilots a profile builds: a new
profile builds one, and that one is chosen among the family's products of typical size, since every follower learns
from it. A profile without the field keeps building two."""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H, portfolio, products, run_import, xlsx
from test_orchestration_pilots import ROWS, _ok

from prism_lca.orchestration import pilots


@pytest.fixture
def plan(monkeypatch):
    monkeypatch.setattr(pilots, "released_families", lambda conn, pid, automatic: set())

    def run(members: list[dict], n: int = 1) -> dict[str, dict]:
        return pilots.plan_roles(None, "pf", members, {"pilots_per_family": n})
    return run


def _soap(pid: str, size: float | None, *, kind: str = "volume", complete: int = 1) -> dict:
    """A product of one family, ``size`` in litres (or kg with ``kind`` mass), with ``complete`` extra fields."""
    fields: dict = {"brand": "Kleen"}
    if size is not None:
        fields["volume" if kind == "volume" else "mass_net"] = {"value": size, "unit": "l" if kind == "volume" else "kg"}
    for f in ("ingredients", "materials", "packaging")[:complete]:
        fields[f] = f"{f} of {pid}"
    return {"id": pid, "family": "Liquid soap", "fields": fields}


def _pilots(roles: dict[str, dict]) -> list[str]:
    return [k for k, v in sorted(roles.items(), key=lambda kv: kv[1].get("rank", 9)) if v["role"] == "pilot"]


def test_a_new_profile_builds_one_pilot_a_profile_without_the_field_two(client, project):
    pid = portfolio(client)
    body = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()["body"]
    assert body["pilots_per_family"] == 1
    assert pilots.pilots_per_family({}) == 2 and pilots.pilots_per_family({"pilots_per_family": 1}) == 1


def test_before_its_first_save_the_plan_goes_by_the_profile_the_profile_tab_shows(client, project):
    """A new portfolio has no profile revision yet: the plan of a run counts one pilot per family, as its Profile tab
    says, not the two a stored profile without the field means."""
    pid = portfolio(client)
    run_import(client, pid, xlsx(ROWS))
    ids = [p["id"] for p in products(client, pid)]
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": ids, "family": "Soap", "state": "confirmed"}, headers=H))
    assert client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()["rev"] == 0
    plan = _ok(client.post(f"{API}/portfolios/{pid}/runs/plan", json={"product_ids": ids}, headers=H))
    assert plan["pilots_per_family"] == 1 and len(plan["pilots"]) == 1 and plan["followers"] == len(ids) - 1


def test_the_first_pilot_is_the_most_complete_of_typical_size_not_the_most_complete_of_all(plan):
    # The most complete product is a travel size, a fifth of the family's median: it does not become the template.
    members = [_soap("travel", 0.1, complete=3), _soap("a", 0.5, complete=2), _soap("b", 0.5), _soap("c", 0.4),
               _soap("d", 0.6)]
    roles = plan(members)
    assert _pilots(roles) == ["a"]
    assert roles["a"]["reason"] == "The most complete data among its family's typical sizes."
    assert {roles[m]["role"] for m in ("travel", "b", "c", "d")} == {"follower"}


def test_typical_reaches_half_as_large_again_either_way_and_no_further(plan):
    # Median 0.6 (both middle sizes of four): 0.4 is exactly 1.5 below it, 0.39 is not.
    assert _pilots(plan([_soap("edge", 0.4, complete=3), _soap("m", 0.6), _soap("x", 0.6), _soap("y", 0.9)])) \
        == ["edge"]
    assert _pilots(plan([_soap("past", 0.39, complete=3), _soap("m", 0.6), _soap("x", 0.6), _soap("y", 0.9)])) \
        == ["m"]


def test_of_two_products_neither_is_typical_by_position_alone(plan):
    # Three times apart, both lie outside half as large again of their middle: the more complete one leads, small or
    # large. Close together, both are typical, and again the more complete one leads.
    for small, large in ((3, 1), (1, 3)):
        roles = plan([_soap("small", 0.1, complete=small), _soap("large", 0.3, complete=large)])
        assert _pilots(roles) == ["small" if small > large else "large"]
        assert next(v for v in roles.values() if v["role"] == "pilot")["reason"] == \
            "The most complete data of its family."
    roles = plan([_soap("small", 0.02, complete=3), _soap("large", 0.044)])
    assert _pilots(roles) == ["small"] and roles["small"]["reason"] == \
        "The most complete data among its family's typical sizes."


def test_a_product_without_a_size_is_not_typical_among_products_with_one(plan):
    assert _pilots(plan([_soap("nosize", None, complete=3), _soap("a", 0.5), _soap("b", 0.5)])) == ["a"]


@pytest.mark.parametrize("members", [
    [_soap("most", None, complete=3), _soap("a", None), _soap("b", None)],
    [_soap("most", 1.0, kind="mass", complete=3), _soap("a", 0.5), _soap("b", 0.5)],
], ids=["no sizes", "sizes of two kinds"])
def test_without_comparable_sizes_the_most_complete_product_is_the_first_pilot(plan, members):
    roles = plan(members)
    assert _pilots(roles) == ["most"]
    assert roles["most"]["reason"] == "The most complete data of its family."


def test_the_first_pilot_is_never_chosen_again_and_three_pilots_are_three_products(plan):
    # The most complete product (not typical) stays in the running for the later pilots; the typical first is not.
    members = [_soap("travel", 0.1, complete=3), _soap("a", 0.5, complete=2), _soap("b", 0.5), _soap("big", 2.0)]
    two = _pilots(plan(members, 2))
    assert two[0] == "a" and len(set(two)) == 2
    three = _pilots(plan(members, 3))
    assert three[0] == "a" and len(set(three)) == 3
