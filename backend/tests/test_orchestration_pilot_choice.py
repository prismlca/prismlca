"""The pilots a person chooses before a run starts (orchestration/pilot_choice.py): in place of the suggested ones,
in the order they are built, for that run only; and refused when the run would not build them."""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H
from test_orchestration_pilots import _build, _ok, _setup, _take

from prism_lca.engine import reservation


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _choice(by_name: dict[str, str], family: str, *names: str) -> dict:
    return {"family": family, "product_ids": [by_name[n] for n in names]}


def _plan(client, pid, by_name, *choice, status=200):
    r = client.post(f"{API}/portfolios/{pid}/runs/plan",
                    json={"product_ids": list(by_name.values()), "pilots": list(choice)}, headers=H)
    assert r.status_code == status, r.text
    return r.json()


def _run(client, pid, by_name, *choice, status=200):
    r = client.post(f"{API}/portfolios/{pid}/runs",
                    json={"product_ids": list(by_name.values()), "pilots": list(choice)}, headers=H)
    assert r.status_code == status, r.text
    return r.json()


def _of(plan: dict, family: str) -> list[tuple[str, str]]:
    return [(p["product"], p["reason"]) for p in plan["pilots"] if p["family"] == family]


def test_the_plan_offers_each_familys_products_and_the_suggested_pilots(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    plan = _plan(client, pid, by_name)
    assert plan["max_pilots"] == 3 and plan["left_out"] == 0
    soap, shampoo = plan["families"]
    assert (soap["family"], shampoo["family"]) == ("Hand soap", "Shampoo")
    assert [p["name"] for p in shampoo["products"]] == \
        ["Shampoo Family", "Shampoo Kids", "Shampoo Mild", "Shampoo Repair"]
    assert shampoo["products"][1]["key"] == "S-2" and shampoo["products"][1]["size"]["value"] > 0
    assert shampoo["suggested"] == [p["product_id"] for p in plan["pilots"] if p["family"] == "Shampoo"]


def test_a_chosen_pilot_replaces_the_suggested_one_in_its_family_only(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    before = _plan(client, pid, by_name)
    chosen = _choice(by_name, "Shampoo", "Shampoo Family")
    assert _of(before, "Shampoo")[0][0] != "Shampoo Family"
    plan = _plan(client, pid, by_name, chosen)
    assert _of(plan, "Shampoo") == [("Shampoo Family", "Chosen by you.")]
    assert _of(plan, "Hand soap") == _of(before, "Hand soap") and plan["followers"] == before["followers"]
    # What the program would take stays named, for the way back.
    assert plan["families"] == before["families"]

    run = _run(client, pid, by_name, chosen)["run"]
    tasks = {t["product_name"]: t for t in run["tasks"]}
    assert run["phase"] == "pilots" and tasks["Shampoo Family"]["role"] == "pilot"
    assert tasks["Shampoo Family"]["plan"]["why"] == "Chosen by you."
    assert {n for n, t in tasks.items() if n.startswith("Shampoo") and t["role"] == "follower"
            and t["plan"]["wave"] is False} == {"Shampoo Mild", "Shampoo Kids", "Shampoo Repair"}


def test_an_added_pilot_is_built_after_the_one_before_it_and_the_kept_one_keeps_its_reason(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    first, why = _of(_plan(client, pid, by_name), "Shampoo")[0]
    added = next(n for n in by_name if n.startswith("Shampoo") and n != first)
    chosen = _choice(by_name, "Shampoo", first, added)
    plan = _plan(client, pid, by_name, chosen)
    assert _of(plan, "Shampoo") == [(first, why), (added, "Chosen by you.")] and plan["followers"] == 4
    # The order is the person's: the other way round, the added one leads.
    turned = _plan(client, pid, by_name, _choice(by_name, "Shampoo", added, first))
    assert [n for n, _ in _of(turned, "Shampoo")] == [added, first]

    run = _run(client, pid, by_name, chosen)["run"]
    order = []
    while (task := _take(client, run["id"])) is not None:
        order.append(task["product_name"])
        _build(client, task)
    assert [n for n in order if n.startswith("Shampoo")] == [first, added] and len(order) == 3


def test_a_suggested_pilot_is_taken_out(client, project):
    pid, by_name = _setup(client, pilots_per_family=2)
    keep = _of(_plan(client, pid, by_name), "Shampoo")[1][0]
    assert [n for n, _ in _of(_plan(client, pid, by_name, _choice(by_name, "Shampoo", keep)), "Shampoo")] == [keep]


def test_a_family_gets_a_pilot_where_the_profile_builds_none(client, project):
    pid, by_name = _setup(client, pilots_per_family=0)
    plan = _plan(client, pid, by_name)
    assert plan["pilots"] == [] and {tuple(f["suggested"]) for f in plan["families"]} == {()}
    run = _run(client, pid, by_name, _choice(by_name, "Shampoo", "Shampoo Kids"))["run"]
    waves = {t["product_name"]: t["plan"].get("wave") for t in run["tasks"] if t["role"] == "follower"}
    # Only the family with a pilot waits for its release.
    assert run["phase"] == "pilots" and {n for n, w in waves.items() if w} == \
        {"Hand soap Lemon", "Hand soap Mint", "Hand soap Rose"}


def test_a_choice_the_run_cannot_build_is_refused_and_leaves_no_run(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    wrong = _choice(by_name, "Shampoo", "Hand soap Mint")
    twice = _choice(by_name, "Shampoo", "Shampoo Kids", "Shampoo Kids")
    fine = _choice(by_name, "Shampoo", "Shampoo Kids")
    for choice in ([wrong], [twice], [fine, fine], [{"family": "Unknown", "product_ids": [by_name["Shampoo Kids"]]}]):
        assert _plan(client, pid, by_name, *choice, status=409)["error"]["code"] == "run_pilot_choice"
        _run(client, pid, by_name, *choice, status=409)
    four = {"family": "Shampoo", "product_ids": [i for n, i in by_name.items() if n.startswith("Shampoo")]}
    _plan(client, pid, by_name, four, status=422)
    assert _ok(client.get(f"{API}/portfolios/{pid}/runs", headers=H))["runs"] == []


def test_products_the_run_leaves_out_and_released_families_are_not_offered(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    chosen = _choice(by_name, "Shampoo", "Shampoo Kids")
    run = _run(client, pid, {n: i for n, i in by_name.items() if n.startswith("Shampoo")}, chosen)["run"]
    # Held by the run that has not ended: neither suggested nor offered, and counted.
    plan = _plan(client, pid, by_name)
    assert plan["left_out"] == 4 and [f["family"] for f in plan["families"]] == ["Hand soap"]
    assert plan["followers"] == 2 and _of(plan, "Shampoo") == []
    _plan(client, pid, by_name, chosen, status=409)

    _build(client, _take(client, run["id"]))
    assert _take(client, run["id"]) is None
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={}, headers=H))
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "cancelled"}, headers=H))
    plan = _plan(client, pid, by_name)
    assert plan["left_out"] == 1 and [f["family"] for f in plan["families"]] == ["Hand soap"]
    refused = _run(client, pid, by_name, _choice(by_name, "Shampoo", "Shampoo Mild"), status=409)
    assert "was released meanwhile" in refused["error"]["message"]


def test_a_run_that_would_build_something_else_than_was_shown_is_refused(client, project):
    pid, by_name = _setup(client, pilots_per_family=2)
    soap = {n: i for n, i in by_name.items() if n.startswith("Hand soap")}
    other = _run(client, pid, soap)["run"]
    plan = _plan(client, pid, by_name)
    shown = {"products": len(by_name) - plan["left_out"], "pilots": [p["product_id"] for p in plan["pilots"]]}
    assert shown["products"] == 4

    def start(shown):
        return client.post(f"{API}/portfolios/{pid}/runs",
                           json={"product_ids": list(by_name.values()), "shown": shown}, headers=H)

    # The other run lets its products go while the dialog is open: this run would take them too.
    _ok(client.post(f"{API}/runs/{other['id']}/state", json={"to": "interrupted"}, headers=H))
    _ok(client.post(f"{API}/runs/{other['id']}/state", json={"to": "cancelled"}, headers=H))
    refused = start(shown)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "run_changed"
    plan = _plan(client, pid, by_name)
    shown = {"products": 7, "pilots": [p["product_id"] for p in plan["pilots"]]}
    # The same pilots in another order are another plan: the first is built first.
    assert start({**shown, "pilots": shown["pilots"][::-1]}).status_code == 409
    assert _ok(start(shown))["run"]["phase"] == "pilots"
