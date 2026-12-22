"""Which queued product a free worker takes next (orchestration/task_order.py): the workers spread over the
families, a begun product goes before its family's fresh ones, and the order never holds a product back or
touches the order of the pilots.
"""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H
from test_orchestration_pilots import _ok, _setup, _take

from prism_lca.engine import reservation
from prism_lca.orchestration import store

SHAMPOOS = ["Shampoo Mild", "Shampoo Kids", "Shampoo Repair", "Shampoo Family"]
SOAPS = ["Hand soap Lemon", "Hand soap Mint", "Hand soap Rose"]


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _sql(sql: str, *args) -> None:
    with store.writing() as conn:
        conn.execute(sql, args)


def _run(client, names: list[str], **profile) -> str:
    """A run over the products in the order given; without pilots unless ``profile`` asks for them."""
    pid, by_name = _setup(client, **{"pilots_per_family": 0, **profile})
    return _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": [by_name[n] for n in names]},
                           headers=H))["run"]["id"]


def _names(client, run_id, n: int) -> list[str]:
    return [_take(client, run_id)["product_name"] for _ in range(n)]


def _state(name: str, state: str, attempts: int = 1) -> None:
    _sql("UPDATE task SET state = ?, attempts = ? WHERE product_revision_id IN (SELECT id FROM product_revision "
         "WHERE json_extract(normalized, '$.name') = ?)", state, attempts, name)


def test_two_workers_take_different_families_however_the_list_is_sorted(client, project):
    run = _run(client, SHAMPOOS + SOAPS)
    assert _names(client, run, 2) == ["Shampoo Mild", "Hand soap Lemon"]
    # Whichever family gets free gives the next product, so each is built one after another.
    _state("Hand soap Lemon", "finished")
    assert _names(client, run, 1) == ["Hand soap Mint"]
    _state("Shampoo Mild", "finished")
    assert _names(client, run, 1) == ["Shampoo Kids"]


def test_the_family_with_the_most_products_queued_goes_first(client, project):
    assert _names(client, _run(client, [*SOAPS, *SHAMPOOS]), 1) == ["Shampoo Mild"]


def test_more_workers_than_families_still_all_get_a_product_and_the_run_ends(client, project):
    run = _run(client, SHAMPOOS + SOAPS)
    taken = _names(client, run, 7)
    assert sorted(taken) == sorted(SHAMPOOS + SOAPS)
    assert [n.startswith("Shampoo") for n in taken] == [True, False] * 3 + [True]  # evenly over both
    assert _take(client, run) is None
    for name in taken:
        _state(name, "finished")
    assert _take(client, run) is None
    assert _ok(client.get(f"{API}/runs/{run}?tasks=false", headers=H))["state"] == "done"


@pytest.mark.parametrize("state", ["provisioning", "running", "gating", "publishing"])
def test_a_product_counts_as_in_work_until_it_has_ended(client, project, state):
    run = _run(client, SHAMPOOS + SOAPS)
    _state("Shampoo Mild", state)
    assert _names(client, run, 1) == ["Hand soap Lemon"]


def test_a_begun_product_goes_before_the_fresh_ones_of_a_larger_family(client, project):
    run = _run(client, SHAMPOOS + SOAPS)
    _state("Hand soap Rose", "queued", attempts=1)  # sent back by a failed check
    assert _names(client, run, 1) == ["Hand soap Rose"]


def test_a_product_sent_back_for_lack_of_budget_was_not_begun(client, project):
    run = _run(client, SHAMPOOS + SOAPS)
    _sql("UPDATE task SET lease = 1 WHERE sort = 6")  # taken once, no attempt started
    assert _names(client, run, 1) == ["Shampoo Mild"]


def test_an_answer_that_sends_a_whole_family_on_does_not_bring_the_workers_together(client, project):
    run = _run(client, SHAMPOOS + SOAPS)
    for name in SHAMPOOS:
        _state(name, "queued", attempts=1)
    assert _names(client, run, 2) == ["Shampoo Mild", "Hand soap Lemon"]


@pytest.mark.parametrize("none", [None, ""])
def test_products_without_a_family_count_each_for_itself(client, project, none):
    run = _run(client, SHAMPOOS + SOAPS)
    _sql("UPDATE task SET family_key = ? WHERE family_key = 'Shampoo'", none)
    _sql("UPDATE product SET family_key = ? WHERE family_key = 'Shampoo'", none)
    # One soap is in work; the four others share nothing with each other, so all go before a second soap.
    assert _names(client, run, 5) == ["Hand soap Lemon", *SHAMPOOS]


def test_a_task_without_a_family_of_its_own_counts_under_its_products(client, project):
    """The targets of a work order carry no family (work_orders.py)."""
    run = _run(client, SHAMPOOS + SOAPS)
    _sql("UPDATE task SET family_key = NULL, role = NULL, plan = NULL")
    assert _names(client, run, 2) == ["Shampoo Mild", "Hand soap Lemon"]


def test_the_pilot_wave_keeps_its_order_and_spreads_only_its_followers(client, project):
    """Soaps were released before: their followers work in the wave. The shampoos' pilots go first, by rank."""
    pid, by_name = _setup(client, pilots_per_family=2)
    _sql("UPDATE product SET family_key = 'Refill' WHERE json_extract((SELECT normalized FROM product_revision r "
         "WHERE r.id = product.current_revision_id), '$.name') IN ('Shampoo Mild', 'Shampoo Kids')")
    earlier = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": [by_name[SOAPS[0]]]},
                              headers=H))["run"]["id"]
    _ok(client.post(f"{API}/runs/{earlier}/state", json={"to": "cancelled"}, headers=H))
    for family in ("Hand soap", "Refill"):
        _sql("INSERT INTO pilot_release (portfolio_id, family_key, run_id, released_at, released_by) "
             "VALUES (?, ?, ?, '2026-01-01', 'you')", pid, family, earlier)
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": [by_name[n] for n in SOAPS + SHAMPOOS]},
                          headers=H))["run"]
    assert run["phase"] == "pilots"
    first = _names(client, run["id"], 3)
    assert first[0] in ("Shampoo Repair", "Shampoo Family")  # its second pilot waits for it
    assert first[1:] == ["Hand soap Lemon", "Shampoo Mild"]
    _state(first[0], "finished")
    assert _names(client, run["id"], 1)[0] in ("Shampoo Repair", "Shampoo Family")
