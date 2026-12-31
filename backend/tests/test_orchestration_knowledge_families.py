"""Which families a knowledge entry concerns (orchestration/knowledge_families.py): only a clear "no" keeps an entry
from a family's workers and models; an entry nobody sorted, a corrected one, an unsure answer and a family whose
products changed all stay open; a person's word stands above the model's.
"""
from __future__ import annotations

import sqlite3

import pytest
from test_orchestration_import import API, H
from test_orchestration_knowledge import _in_hand, _ok, _setup, _write, read_all
from test_orchestration_knowledge_recheck import _binding, _open, _publish

from prism_lca.engine import reservation
from prism_lca.orchestration import schema, store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _three(client):
    """Two shampoos and a soap in hand, and an entry the first shampoo's worker wrote."""
    pid, ids = _setup(client)
    _family(client, pid, ids[-1:], "Soap")
    held = _in_hand(client, pid, ids)
    assert _write(client, held[0]["attempt"], topic="Cap material", statement="PP.")["entry"]["id"] == "K-0001"
    return pid, ids, held


def _family(client, pid, ids, name):
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": ids, "family": name, "state": "confirmed"}, headers=H))


def _pending(client, pid) -> dict:
    return _ok(client.get(f"{API}/portfolios/{pid}/knowledge-sorting", headers=H))


def _answer(client, pid, states=None, **answer) -> dict:
    states = states or {f["name"]: f["state"] for f in _pending(client, pid)["families"]}
    body = {"model": "m", "states": states, "answers": [{"id": "K-0001", "version": 1, "asked": ["Soap"], **answer}]}
    return _ok(client.post(f"{API}/portfolios/{pid}/knowledge-sorting", json=body, headers=H))


def _decide(client, families, concerns, version=1):
    return client.post(f"{API}/knowledge/K-0001/families", headers=H,
                       json={"version": version, "families": families, "concerns": concerns})


def _briefed(client, held) -> list[str]:
    return [e["id"] for e in _ok(client.get(f"{API}/tasks/{held['task']['id']}/briefing", headers=H))["knowledge"]]


def _stands(client) -> dict[str, str]:
    found = _ok(client.get(f"{API}/knowledge/K-0001", headers=H))["families"]["list"]
    return {f["family"]: f["stands"] for f in found}


def test_a_new_entry_reaches_every_family_until_it_is_sorted_out(client, project):
    pid, _ids, (_a, b, soap) = _three(client)
    asked = _pending(client, pid)
    assert asked["entries"] == ["K-0001"] and asked["questions"] == []
    assert asked["texts"]["K-0001"]["home"] == "Shampoo"
    assert {f["name"] for f in asked["families"]} == {"Shampoo", "Soap"} and all(f["examples"] for f in asked["families"])
    assert _briefed(client, soap) == ["K-0001"] and _stands(client) == {"Shampoo": "home", "Soap": "open"}

    assert _answer(client, pid, excluded=["Soap"], reason="Bars have no cap.") == {"taken": 1}
    assert _briefed(client, soap) == [] and _briefed(client, b) == ["K-0001"]
    assert _stands(client)["Soap"] == "no" and _pending(client, pid)["entries"] == []
    row = _ok(client.get(f"{API}/portfolios/{pid}/knowledge", headers=H))["entries"][0]
    assert row["reach"] == {"concerned": 1, "open": 0, "of": 2}


@pytest.mark.parametrize("answer, stands", [
    ({}, "unsure"),  # a family the answer does not name
    ({"concerns": ["Soap"], "excluded": ["Soap"]}, "unsure"),  # and one it names twice
    ({"concerns": ["Soap"]}, "yes"),
    ({"every": True}, "yes"),
])
def test_only_a_clear_no_keeps_an_entry_from_a_family(client, project, answer, stands):
    pid, _ids, (_a, _b, soap) = _three(client)
    _answer(client, pid, **answer)
    assert _stands(client)["Soap"] == stands and _briefed(client, soap) == ["K-0001"]
    assert _pending(client, pid)["texts"] == {}  # asked once, not again and again


def test_a_correction_and_a_changed_family_are_asked_again(client, project):
    pid, ids, (a, _b, _soap) = _three(client)
    before = {f["name"]: f["state"] for f in _pending(client, pid)["families"]}
    _answer(client, pid, excluded=["Soap"])
    # The soap family gets another product: the "no" was said of the ones it had.
    _family(client, pid, ids[1:2], "Soap")
    assert _stands(client)["Soap"] == "open"
    # An answer to the question put before does not count for the family as it is now.
    _answer(client, pid, states=before, excluded=["Soap"])
    assert _stands(client)["Soap"] == "open"
    _answer(client, pid, excluded=["Soap"])
    # A family that comes later is asked about by itself; one a general rule concerns is not.
    _family(client, pid, ids[1:2], "Tealight")
    later = _pending(client, pid)
    assert later["entries"] == [] and later["questions"] == [{"family": "Tealight", "entries": ["K-0001"]}]
    _ok(client.post(f"{API}/attempts/{a['attempt']}/knowledge/K-0001/replace", headers=H, json={
        "version": 1, "entry": {"statement": "PE."}, "reason": "The label.", "shown": read_all()}))
    assert _pending(client, pid)["entries"] == ["K-0001"]
    assert _answer(client, pid, excluded=["Soap"]) == {"taken": 0}  # the answer was about v1
    _answer(client, pid, version=2, every=True)
    _family(client, pid, ids[1:2], "Bin liner")
    assert _pending(client, pid)["texts"] == {} and _stands(client)["Bin liner"] == "yes"


def test_a_person_stands_above_the_model_and_their_own_entries_are_not_sorted(client, project):
    pid, _ids, (_a, _b, soap) = _three(client)
    assert _decide(client, ["Soap"], False).status_code == 200
    _answer(client, pid, every=True)
    assert _stands(client)["Soap"] == "no" and _briefed(client, soap) == []
    assert _decide(client, ["Shampoo"], False).status_code == 409  # its own family
    assert _decide(client, ["Candle"], False).status_code == 422
    assert _decide(client, ["Soap"], True, version=2).status_code == 409
    for topic, family in (("Transport", "all"), ("Pump", "Shampoo")):
        _ok(client.post(f"{API}/portfolios/{pid}/knowledge", headers=H, json={"entry": {
            "topic": topic, "statement": "x", "basis": "x", "estimated": True, "scope": {"family": family}}}))
    assert _pending(client, pid)["texts"] == {}
    assert _briefed(client, soap) == ["K-0002"]


def test_a_finished_model_is_not_checked_against_an_entry_sorted_out_and_the_entry_is_listed(client, project):
    pid, _ids, (_a, _b, soap) = _three(client)
    _publish(client, soap, {})
    binding = _binding(soap["task"]["id"])
    kept = f"{API}/portfolios/{pid}/knowledge-sorting/kept-back"
    assert _open(binding) == [("K-0001", 1)] and _ok(client.get(kept, headers=H))["entries"] == []
    _answer(client, pid, excluded=["Soap"])
    assert _open(binding) == []
    assert _ok(client.get(kept, headers=H))["entries"] == [
        {"id": "K-0001", "version": 1, "topic": "Cap material", "families": ["Soap"], "models": 1}]
    assert _decide(client, ["Soap"], True).status_code == 200
    assert _open(binding) == [("K-0001", 1)]


def test_what_finds_no_room_in_a_briefing_is_named_by_topic(client, project):
    pid, _ids, (_a, _b, soap) = _three(client)
    for n in range(12):
        _ok(client.post(f"{API}/portfolios/{pid}/knowledge", headers=H, json={"distinct_from": [
            e["id"] for e in read_all()], "entry": {"topic": f"Matter {n:02d}", "statement": "x", "basis": "x",
                                                    "estimated": True, "scope": {"family": "Soap"}}}))
    b = _ok(client.get(f"{API}/tasks/{soap['task']['id']}/briefing", headers=H))
    assert len(b["knowledge"]) == 12 and "K-0001" not in [e["id"] for e in b["knowledge"]]
    assert b["knowledge_more"] == [{"id": "K-0001", "topic": "Cap material"}]


def test_a_product_without_a_family_gets_the_general_rules_and_what_nobody_sorted(client, project):
    pid, _ids, (_a, _b, soap) = _three(client)
    with store.writing() as conn:
        conn.execute("UPDATE product SET family_key = NULL WHERE id = ?", (soap["task"]["product_id"],))
        conn.execute("UPDATE task SET family_key = NULL WHERE id = ?", (soap["task"]["id"],))
        conn.execute("UPDATE product SET family_key = 'Soap' WHERE id = ?", (_b["task"]["product_id"],))
    assert _briefed(client, soap) == ["K-0001"]
    _answer(client, pid, concerns=["Soap"])
    assert _briefed(client, soap) == []  # it concerns some families: nobody can say whether this product's
    _answer(client, pid, every=True)
    assert _briefed(client, soap) == ["K-0001"]


def test_an_entry_from_before_belongs_to_its_authors_family(client, project):
    pid, _ids, _held = _three(client)
    with store.writing() as conn:  # as a worker could write it once: for every family
        conn.execute("UPDATE knowledge SET family_key = NULL WHERE id = 'K-0001'")
    assert _pending(client, pid)["texts"]["K-0001"]["home"] == "Shampoo"
    _answer(client, pid, excluded=["Soap", "Shampoo"], asked=["Soap", "Shampoo"])
    assert _stands(client) == {"Shampoo": "yes", "Soap": "no"} and _pending(client, pid)["texts"] == {}


def test_a_request_is_booked_once_and_with_its_run(client, project):
    pid, _ids, (a, _b, _soap) = _three(client)
    url = f"{API}/portfolios/{pid}/knowledge-sorting/ledger"
    row = {"run_id": a["run"], "request_id": "g1", "model": "m", "cost_usd": 0.02}
    assert _ok(client.post(url, json=row, headers=H)) == {"booked": True, "spent_usd": 0.02}
    assert _ok(client.post(url, json=row, headers=H)) == {"booked": False, "spent_usd": 0.02}
    assert _ok(client.post(url, json={"request_id": "g2", "cost_usd": 0.5}, headers=H)) == {
        "booked": True, "spent_usd": None}
    assert client.post(url, json={"run_id": "nope", "cost_usd": 1}, headers=H).status_code == 404


def test_deleting_the_portfolio_takes_its_sorting_along(client, project):
    pid, _ids, (a, _b, _soap) = _three(client)
    _answer(client, pid, excluded=["Soap"])
    _ok(client.post(f"{API}/portfolios/{pid}/knowledge-sorting/ledger", json={"cost_usd": 0.1}, headers=H))
    _ok(client.post(f"{API}/runs/{a['run']}/state", json={"to": "cancelled"}, headers=H))
    from prism_lca.orchestration import portfolios

    portfolios._delete_rows(store.data_dir(), pid)
    with store.reading() as conn:
        assert [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("knowledge_family", "sorting_ledger")] == [0, 0]


def test_the_migration_sorts_only_the_entries_workers_wrote_for_every_family():
    conn = sqlite3.connect(":memory:")
    number = next(i for i, m in enumerate(schema.MIGRATIONS) if "CREATE TABLE knowledge_family" in m)
    for sql in schema.MIGRATIONS[:number]:
        conn.executescript(sql)
    for kid, family, role in (("K-1", None, "pilot"), ("K-2", None, "person"), ("K-3", "Soap", "follower")):
        conn.execute("INSERT INTO knowledge (id, portfolio_id, family_key, version, state, body, created_at, "
                     "created_by, author_role) VALUES (?, 'p', ?, 1, 'active', '{}', 'x', 'x', ?)", (kid, family, role))
    conn.commit()
    conn.executescript(schema.MIGRATIONS[number])
    assert dict(conn.execute("SELECT id, spread FROM knowledge").fetchall()) == {"K-1": 1, "K-2": 0, "K-3": 0}
