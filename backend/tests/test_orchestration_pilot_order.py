"""The order of the pilot wave (orchestration/pilots.py ``after_earlier_pilots``, runs.take_next): a family's pilots
are built one after another — the first pilot of every family before any second, and a later one only once the
earlier ones of its family are no longer queued or being built — and the order never stalls a run or ends it early.
"""
from __future__ import annotations

import json

import pytest
from test_orchestration_import import API, H
from test_orchestration_pilots import _build, _ok, _setup, _take

from prism_lca.engine import reservation
from prism_lca.orchestration import pilots, store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _run(client, pid, ids) -> dict:
    return _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids}, headers=H))["run"]


def _shampoos(by_name) -> list[str]:
    return [i for n, i in by_name.items() if n.startswith("Shampoo")]


def _set(task_id, **fields) -> None:
    with store.writing() as conn:
        for k, v in fields.items():
            conn.execute(f"UPDATE task SET {k} = ? WHERE id = ?", (v, task_id))


def _ranks(client, run_id) -> dict[str, int | None]:
    run = _ok(client.get(f"{API}/runs/{run_id}", headers=H))
    return {t["product_name"]: (t["plan"] or {}).get("rank") for t in run["tasks"] if t["role"] == "pilot"}


def test_the_first_pilot_of_every_family_goes_first_and_a_second_waits_for_its_first(client, project):
    pid, by_name = _setup(client)
    run = _run(client, pid, list(by_name.values()))
    ranks = _ranks(client, run["id"])
    # The order they were chosen in: the typical size first, the other end of the sizes second.
    assert ranks["Shampoo Repair"] == 1 and ranks["Shampoo Family"] == 2 and ranks["Hand soap Rose"] == 2

    taken = {t["product_name"]: t for t in (_take(client, run["id"]), _take(client, run["id"]))}
    # The first pilot of each family, before either family's second.
    assert {ranks[n] for n in taken} == {1} and "Shampoo Repair" in taken
    hand_soap = next(t for n, t in taken.items() if n.startswith("Hand soap"))
    # Both second pilots wait while their first pilots are being built; the run waits with them, not done.
    assert _take(client, run["id"]) is None
    assert _ok(client.get(f"{API}/runs/{run['id']}?tasks=false", headers=H))["state"] == "running"

    _build(client, taken["Shampoo Repair"])
    assert _take(client, run["id"])["product_name"] == "Shampoo Family"
    assert _take(client, run["id"]) is None  # the hand soaps' second still waits for its first
    _build(client, hand_soap)
    assert _take(client, run["id"])["product_name"] == "Hand soap Rose"


@pytest.mark.parametrize("ended", ["interrupted", "waiting_for_decision", "needs_attention", "failed", "taken_over",
                                   "cancelled", "finished"])
def test_a_second_pilot_goes_on_however_its_first_ended_or_once_it_stands_stopped(client, project, ended):
    pid, by_name = _setup(client)
    run = _run(client, pid, _shampoos(by_name))
    first = _take(client, run["id"])
    assert first["product_name"] == "Shampoo Repair" and _take(client, run["id"]) is None
    _set(first["id"], state=ended)
    assert _take(client, run["id"])["product_name"] == "Shampoo Family"


def test_with_three_pilots_the_third_waits_for_the_second(client, project):
    pid, by_name = _setup(client, pilots_per_family=3)
    run = _run(client, pid, _shampoos(by_name))
    ranks = _ranks(client, run["id"])
    assert sorted(r for r in ranks.values() if r) == [1, 2, 3]
    first = _take(client, run["id"])
    assert ranks[first["product_name"]] == 1 and _take(client, run["id"]) is None
    _build(client, first)
    second = _take(client, run["id"])
    assert ranks[second["product_name"]] == 2 and _take(client, run["id"]) is None
    _build(client, second)
    assert ranks[_take(client, run["id"])["product_name"]] == 3


def test_a_pilot_that_started_before_does_not_wait_again(client, project):
    """Its first pilot came back to the queue after it had started (a decision answered): the second, sent back
    by a failed check, goes on beside it instead of waiting a second time."""
    pid, by_name = _setup(client)
    run = _run(client, pid, _shampoos(by_name))
    first = _take(client, run["id"])
    _set(first["id"], state="waiting_for_decision")
    second = _take(client, run["id"])
    assert second["product_name"] == "Shampoo Family"
    _ok(client.post(f"{API}/tasks/{second['id']}/start", headers=H))  # its start is decided when it is provisioned
    _set(first["id"], state="queued")
    _set(second["id"], state="queued")
    assert _take(client, run["id"])["product_name"] == "Shampoo Repair"
    assert _take(client, run["id"])["product_name"] == "Shampoo Family"


def test_a_run_created_before_the_order_builds_its_pilots_side_by_side(client, project):
    pid, by_name = _setup(client)
    run = _run(client, pid, _shampoos(by_name))
    with store.writing() as conn:
        for tid, plan in conn.execute("SELECT id, plan FROM task WHERE run_id = ?", (run["id"],)).fetchall():
            conn.execute("UPDATE task SET plan = ? WHERE id = ?",
                         (json.dumps({k: v for k, v in json.loads(plan).items() if k not in ("rank", "after")}), tid))
    assert {_take(client, run["id"])["product_name"], _take(client, run["id"])["product_name"]} == {
        "Shampoo Repair", "Shampoo Family"}


def test_a_later_pilot_names_its_earlier_ones_and_only_it_looks_them_up(client, project):
    """The wait is a look-up of the earlier pilots by their ids: a first pilot, and a product without a family, has
    nothing to look up, so a run of thousands of them takes its next task as fast as one of ten."""
    pid, by_name = _setup(client, pilots_per_family=3)
    run = _run(client, pid, [i for n, i in by_name.items() if n.startswith("Shampoo")])
    with store.reading() as conn:
        plans = {r["id"]: json.loads(r["plan"]) for r in conn.execute(
            "SELECT id, plan FROM task WHERE run_id = ? AND role = 'pilot'", (run["id"],))}
        by_rank = {p["rank"]: (tid, p) for tid, p in plans.items()}
        assert sorted(by_rank) == [1, 2, 3] and "after" not in by_rank[1][1]
        assert by_rank[2][1]["after"] == [by_rank[1][0]]
        assert sorted(by_rank[3][1]["after"]) == sorted([by_rank[1][0], by_rank[2][0]])
        query = (f"EXPLAIN QUERY PLAN SELECT t.id FROM task t WHERE t.run_id = ? AND {pilots.after_earlier_pilots()}")
        steps = " ".join(r["detail"] for r in conn.execute(query, (run["id"],)))
        assert "SEARCH e USING INDEX sqlite_autoindex_task_1 (id=?)" in steps and "SCAN e" not in steps, steps


def test_a_pilot_left_waiting_with_nothing_in_hand_is_taken_all_the_same(client, project, monkeypatch):
    """Should the order ever leave every queued pilot waiting while nothing is being built, the run takes one
    anyway: it never ends, nor waits for a release, while a pilot is still to build."""
    pid, by_name = _setup(client)
    run = _run(client, pid, _shampoos(by_name))
    monkeypatch.setattr(pilots, "after_earlier_pilots", lambda: "0")
    assert _take(client, run["id"])["product_name"] == "Shampoo Repair"
    assert _take(client, run["id"]) is None  # one is being built: the others wait for it
    assert _ok(client.get(f"{API}/runs/{run['id']}?tasks=false", headers=H))["state"] == "running"
