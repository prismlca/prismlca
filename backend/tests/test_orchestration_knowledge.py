"""The knowledge base and claims of a portfolio (orchestration/knowledge.py, claims.py, worker_knowledge.py):
two products built at once never leave contradicting entries side by side, a correction names every model
that used the entry and leaves the published ones stale, and a question one worker researches is not
researched twice.
"""
from __future__ import annotations

import json

import pytest
from test_orchestration_import import API, ROWS, H, portfolio, products, run_import, xlsx

from prism_lca.engine import reservation
from prism_lca.orchestration import store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def _setup(client, family: str | None = "Shampoo") -> tuple[str, list[str]]:
    pid = portfolio(client)
    run_import(client, pid, xlsx(ROWS))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    # Every product its own pilot here: the pilot wave is pilots.py's test.
    body = dict(cur["body"], background={"database": ""}, pilots_per_family=0)
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": body}, headers=H))
    ids = [p["id"] for p in products(client, pid)]
    if family:
        _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                        json={"product_ids": ids, "family": family, "state": "confirmed"}, headers=H))
    return pid, ids


def _in_hand(client, pid, ids) -> list[dict]:
    """Each product's task taken, its model created and bound, and an attempt running: ``{task, attempt}``,
    in the order of ``ids`` (a run hands them out in its own order)."""
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids}, headers=H))["run"]
    out = {}
    for _ in ids:
        task = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
        n = ids.index(task["product_id"])
        name, birth = f"Model {n}", f"op-k{n}"
        _ok(client.post("/api/v1/databases/foreground", json={"name": name, "birth": birth}, headers=H))
        _ok(client.post(f"{API}/tasks/{task['id']}/bind", json={"lease": task["lease"], "database": name,
                                                                "birth": birth}, headers=H))
        attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts",
                                  json={"lease": task["lease"], "turn_id": f"t-{n}", "chat_id": f"c{n}"}, headers=H))
        out[n] = {"task": task, "attempt": attempt["id"], "database": name, "run": run["id"]}
    return [out[n] for n in range(len(ids))]


def read_all() -> list[dict]:
    """Every entry at its current version: what the worker of a test that is not about reading sends as ``shown``,
    as if it had read the whole base."""
    with store.reading() as conn:
        rows = conn.execute("SELECT id, version FROM knowledge").fetchall() if conn is not None else []
    return [{"id": r["id"], "version": r["version"]} for r in rows]


def _write(client, attempt, **entry) -> dict:
    """A worker's write; ``shown`` ({id: version}) is what it has read, by default everything."""
    distinct = entry.pop("distinct_from", [])
    shown = entry.pop("shown", None)
    room = {"room": entry.pop("room")} if "room" in entry else {}
    base = {"basis": "Typical for the category.", "estimated": True}
    body = {"entry": {**base, **entry}, "distinct_from": distinct,
            "shown": read_all() if shown is None else [{"id": kid, "version": v} for kid, v in shown.items()], **room}
    return _ok(client.post(f"{API}/attempts/{attempt}/knowledge", json=body, headers=H))


def _publish(client, held) -> dict:
    task, attempt = held["task"], held["attempt"]
    _ok(client.post(f"{API}/attempts/{attempt}/finish",
                    json={"status": "done", "summary": "built", "self_score": 70}, headers=H))
    _ok(client.post(f"{API}/attempts/{attempt}/end", json={"outcome": "answered", "cost_usd": 0.1}, headers=H))
    _ok(client.post(f"{API}/tasks/{task['id']}/after-turn", json={"lease": task["lease"], "attempt_id": attempt},
                    headers=H))
    # Publishing needs the workspace's holder (the run's commit boundary).
    held = reservation.acquire("Autumn")
    try:
        return _ok(client.post(f"{API}/tasks/{task['id']}/publish",
                               json={"lease": task["lease"], "attempt_id": attempt, "report": {"passed": True}},
                               headers={**H, "X-Prism-Reservation": held["token"]}))
    finally:
        reservation.release(held["token"])


def test_two_products_at_once_never_leave_two_answers_to_one_question(client, project):
    pid, ids = _setup(client)
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": ids[-1:], "family": "Soap", "state": "confirmed"}, headers=H))
    a, b, c = _in_hand(client, pid, ids)
    first = _write(client, a["attempt"], topic="Water share of a shampoo", statement="About 80 % water.",
                   key="composition.water_fraction", value=0.8, unit="kg/kg")["entry"]
    assert first["id"] == "K-0001" and first["scope"]["family"] == "Shampoo"  # the writer's family by default
    # The same quantity from the other product: refused with the entry that already answers it.
    same_key = _write(client, b["attempt"], topic="Shampoo water content", statement="70 % water.",
                      key="Composition.Water_Fraction", value=0.7, unit="kg/kg")
    assert same_key["code"] == "knowledge_exists" and [e["id"] for e in same_key["entries"]] == ["K-0001"]
    # A topic that only resembles it is refused too, until the writer says it is a different matter.
    similar = _write(client, b["attempt"], topic="Water share of a shampoo bottle", statement="None.")
    assert similar["code"] == "knowledge_similar" and similar["entries"][0]["id"] == "K-0001"
    other = _write(client, b["attempt"], topic="Water share of a shampoo bottle", statement="None.",
                   distinct_from=["K-0001"])
    assert other["entry"]["id"] == "K-0002"
    # Another family's entry nobody has sorted yet does not meet this one: no refusal.
    soap = _write(client, c["attempt"], topic="Water share of a shampoo", statement="Soap: 30 %.",
                  key="composition.water_fraction", value=0.3, unit="kg/kg")
    assert soap["entry"]["scope"]["family"] == "Soap"
    # A worker names no family: one it gives all the same is dropped, and the entry belongs to its own.
    named = _write(client, b["attempt"], topic="Shampoo thickener", statement="Salt.", scope={"family": "all"})
    assert named["entry"]["scope"]["family"] == "Shampoo"
    # A person names one: a family no product has would hold for none, and is refused with those there are.
    nowhere = _ok(client.post(f"{API}/portfolios/{pid}/knowledge", headers=H, json={"entry": {
        "topic": "Pump", "statement": "PP.", "basis": "x", "estimated": True, "scope": {"family": "Hair care"}}}))
    assert nowhere["code"] == "knowledge_invalid"
    assert 'Its families: "Shampoo", "Soap"' in nowhere["refused"]
    # Each writer's model uses what it wrote.
    entries = {e["id"]: e for e in _ok(client.get(f"{API}/portfolios/{pid}/knowledge", headers=H))["entries"]}
    assert entries["K-0001"]["uses"] == 1 and entries["K-0002"]["uses"] == 1


def test_a_worker_writes_only_once_it_has_read_what_others_wrote_for_its_family(client, project):
    pid, ids = _setup(client)
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": ids[-1:], "family": "Soap", "state": "confirmed"}, headers=H))
    a, b, c = _in_hand(client, pid, ids)
    # Nothing it has not read: the write goes through as before.
    k1 = _write(client, a["attempt"], topic="Surfactant proxy for shampoos", shown={},
                statement="Sodium laureth sulfate as fatty alcohol sulfate.")["entry"]
    # The other shampoo's worker read the base before K-0001 existed: refused, with the entry in full.
    unread = _write(client, b["attempt"], topic="Betaine in rinse-off products", shown={},
                    statement="Cocamidopropyl betaine as a non-ionic surfactant.")
    assert unread["code"] == "knowledge_unread" and [e["id"] for e in unread["entries"]] == ["K-0001"]
    assert unread["entries"][0]["statement"] == k1["statement"]
    assert unread["refused"].startswith("Not saved: K-0001 hold for this scope")
    assert "within your task" in unread["refused"] and unread["refused"].endswith("send this call again.")
    # distinct_from names ids and waives nothing: unread is unread.
    assert _write(client, b["attempt"], topic="Betaine in rinse-off products", shown={}, distinct_from=["K-0001"],
                  statement="Cocamidopropyl betaine as a non-ionic surfactant.")["code"] == "knowledge_unread"
    # Read now: the same call goes through. What this attempt wrote itself it has read.
    assert _write(client, b["attempt"], topic="Betaine in rinse-off products", shown={"K-0001": 1},
                  statement="Cocamidopropyl betaine as a non-ionic surfactant.")["entry"]["id"] == "K-0002"
    assert _write(client, b["attempt"], topic="Shampoo bottle mass", statement="40 g.",
                  shown={"K-0001": 1})["entry"]["id"] == "K-0003"
    # Another family's entries are not its scope; the soap worker writes without having read them.
    soap = _write(client, c["attempt"], topic="Soap base dataset", statement="Soap production.", shown={})
    assert soap["entry"]["scope"]["family"] == "Soap"
    # A correction since the version read counts as unread; so does an entry of its own another worker corrected.
    _ok(client.post(f"{API}/attempts/{b['attempt']}/knowledge/K-0001/replace",
                    json={"version": 1, "entry": {"statement": "SLES as fatty alcohol sulfate, 70 % active."},
                          "reason": "Active content.", "shown": read_all()}, headers=H))
    changed = _write(client, a["attempt"], topic="Fragrance proxy", statement="Organic chemical, unspecified.",
                     shown={"K-0001": 1, "K-0002": 1, "K-0003": 1})
    assert changed["code"] == "knowledge_unread" and [e["id"] for e in changed["entries"]] == ["K-0001"]
    # Once the soap entry is known to concern shampoos too, it is one to read; not decided, it holds no write up.
    seen = {"K-0001": 2, "K-0002": 1, "K-0003": 1}
    assert _write(client, a["attempt"], topic="Dyestuff dataset choice", statement="Organic chemical.",
                  shown=seen)["entry"]["id"] == "K-0005"
    _ok(client.post(f"{API}/knowledge/K-0004/families", headers=H,
                    json={"version": 1, "families": ["Shampoo"], "concerns": True}))
    shared = _write(client, a["attempt"], topic="Preservative substance", statement="Organic chemical.", shown=seen)
    assert shared["code"] == "knowledge_unread" and [e["id"] for e in shared["entries"]] == ["K-0004"]
    # A person writes without such a count and is never refused for it; for a worker, a person's entry is one to
    # read like any other, and a withdrawn one is none.
    person = _ok(client.post(f"{API}/portfolios/{pid}/knowledge",
                             json={"entry": {"topic": "Electricity mix", "statement": "Country of sale.",
                                             "basis": "Profile.", "estimated": False, "scope": {"family": "all"}}},
                             headers=H))["entry"]
    assert person["id"] == "K-0006"
    _ok(client.post(f"{API}/knowledge/K-0004/withdraw", json={"version": 1, "reason": "Wrong dataset."}, headers=H))
    seen_all = {"K-0001": 2, "K-0002": 1, "K-0003": 1}
    by_person = _write(client, a["attempt"], topic="Filling energy per kilogram", statement="0.1 kWh/kg.", shown=seen_all)
    assert by_person["code"] == "knowledge_unread" and [e["id"] for e in by_person["entries"]] == ["K-0006"]
    # A worker's call without the count is not one the route takes.
    bare = client.post(f"{API}/attempts/{a['attempt']}/knowledge", headers=H,
                       json={"entry": {"topic": "Pallet", "statement": "x", "basis": "b", "estimated": True}})
    assert bare.status_code == 422


def test_a_similar_entry_and_an_unread_one_come_in_one_refusal(client, project):
    pid, ids = _setup(client)
    a, b = _in_hand(client, pid, ids[:2])
    _write(client, a["attempt"], topic="Water share of a shampoo", statement="About 80 % water.", shown={})
    _write(client, a["attempt"], topic="Cap material", statement="PP.", shown={})
    # b has read K-0001, not K-0002: one refusal names both, the similar one first; distinct_from for the similar
    # one, and the unread one counts as read once shown, so one more call is enough.
    out = _write(client, b["attempt"], topic="Water share of a shampoo bottle", statement="None.", shown={"K-0001": 1})
    assert out["code"] == "knowledge_similar" and [e["id"] for e in out["entries"]] == ["K-0001", "K-0002"]
    assert "distinct_from: [K-0001]." in out["refused"] and "Read too, below: K-0002" in out["refused"]
    again = _write(client, b["attempt"], topic="Water share of a shampoo bottle", statement="None.",
                   shown={"K-0001": 1, "K-0002": 1}, distinct_from=["K-0001"])
    assert again["entry"]["id"] == "K-0003"


def _replace(client, attempt, kid, version, shown=None, reason="It was wrong.", **entry) -> dict:
    """A worker's correction; ``shown`` ({id: version}) is what it has read, by default nothing."""
    return _ok(client.post(f"{API}/attempts/{attempt}/knowledge/{kid}/replace", headers=H, json={
        "version": version, "entry": entry, "reason": reason,
        "shown": [{"id": k, "version": v} for k, v in (shown or {}).items()]}))


def test_a_worker_corrects_its_own_entry_whatever_it_has_not_read(client, project):
    pid, ids = _setup(client)
    a, b = _in_hand(client, pid, ids[:2])
    _write(client, a["attempt"], topic="Water share of a shampoo", statement="80 %.", scope={"family": "all"})
    for n in range(3):
        _write(client, b["attempt"], topic=("Pallet pattern", "Cap colour", "Label glue")[n], statement="Set.")
    # One like it stands beside it, written as a different matter and never shown to the first writer.
    _write(client, b["attempt"], topic="Water share of a shampoo bottle", statement="85 %.", distinct_from=["K-0001"])
    assert _replace(client, a["attempt"], "K-0001", 1, statement="82 %.")["entry"]["version"] == 2
    # The version it names still has to be the one in force, and another entry's question stays that entry's.
    assert _replace(client, a["attempt"], "K-0001", 1, statement="83 %.")["code"] == "knowledge_moved_on"
    taken = _replace(client, a["attempt"], "K-0001", 2, topic="Cap colour", scope={"family": "Shampoo"})
    assert taken["code"] == "knowledge_exists" and [e["id"] for e in taken["entries"]] == ["K-0003"]
    # Corrected by another worker, it is that one's: the first writer reads it before correcting it again.
    assert _replace(client, b["attempt"], "K-0001", 2, {"K-0001": 2}, statement="81 %.")["entry"]["version"] == 3
    assert _replace(client, a["attempt"], "K-0001", 3, statement="82 %.")["code"] == "knowledge_unread"


def test_a_person_corrects_the_topic_but_a_playbook_stays_where_a_release_finds_it(client, project):
    pid, ids = _setup(client)
    (a,) = _in_hand(client, pid, ids[:1])
    _write(client, a["attempt"], topic="Bottle: a tray", statement="It is a pouch.")
    _write(client, a["attempt"], topic="Playbook", statement="Bottle first.", scope={"family": "Shampoo"})

    def correct(kid, **entry):
        return _ok(client.post(f"{API}/knowledge/{kid}/replace", headers=H,
                               json={"version": 1, "entry": entry, "reason": "It named the old answer."}))

    out = correct("K-0001", topic="Bottle: a pouch")["entry"]
    assert out["topic"] == "Bottle: a pouch" and out["statement"] == "It is a pouch."
    # The next release finds the playbook by its topic and scope: moved, it would get a second one beside it.
    for moved in ({"topic": "Order of work"}, {"scope": {"family": "all"}},
                  {"scope": {"family": "Shampoo", "material": "PET"}}):
        assert "keeps the topic “Playbook”" in correct("K-0002", **moved)["refused"]
    by_worker = _replace(client, a["attempt"], "K-0002", 1, scope={"material": "PET"})
    assert "keeps the topic “Playbook”" in by_worker["refused"]
    assert correct("K-0002", topic="playbook", statement="Cap first.")["entry"]["version"] == 2


def test_a_correction_of_anothers_entry_brings_all_its_family_holds_in_one_refusal(client, project):
    pid, ids = _setup(client)
    a, b = _in_hand(client, pid, ids[:2])
    _write(client, a["attempt"], topic="Water share of a shampoo", statement="80 %.")
    _write(client, a["attempt"], topic="Water share of a shampoo bottle", statement="85 %.", distinct_from=["K-0001"])
    _write(client, a["attempt"], topic="Pallet pattern", statement="Euro pallet.")
    first = _replace(client, b["attempt"], "K-0002", 1, statement="82 %.")
    assert first["code"] == "knowledge_unread" and [e["id"] for e in first["entries"]] == ["K-0002", "K-0001", "K-0003"]
    assert first["refused"].startswith("Not corrected yet: you have not been shown K-0002, K-0001, K-0003 at the current")
    # Read, the similar one does not stand in the way: no distinct_from is asked for, and none could be given.
    assert _replace(client, b["attempt"], "K-0002", 1, {"K-0001": 1, "K-0002": 1, "K-0003": 1},
                    statement="82 %.")["entry"]["version"] == 2
    # Neither does it for a person, who corrects from the Knowledge tab.
    by_person = _ok(client.post(f"{API}/knowledge/K-0002/replace", headers=H,
                                json={"version": 2, "entry": {"statement": "83 %."}, "reason": "Measured."}))
    assert by_person["entry"]["version"] == 3


def test_a_correction_waits_until_the_worker_has_read_the_entry_and_what_its_new_scope_holds(client, project):
    pid, ids = _setup(client)
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": ids[-1:], "family": "Soap", "state": "confirmed"}, headers=H))
    a, b, c = _in_hand(client, pid, ids)
    _write(client, a["attempt"], topic="Bottle material", statement="HDPE.", shown={})
    _write(client, c["attempt"], topic="Soap wrapper", statement="Paper.", shown={})

    def replace(attempt, shown, **entry):
        return _ok(client.post(f"{API}/attempts/{attempt}/knowledge/K-0001/replace", headers=H, json={
            "version": 1, "entry": entry, "reason": "The label says PET.",
            "shown": [{"id": k, "version": v} for k, v in shown.items()]}))

    # Naming the version does not show what the entry says: the entry itself comes back to be read.
    first = replace(b["attempt"], {}, statement="PET.")
    assert first["code"] == "knowledge_unread" and [e["id"] for e in first["entries"]] == ["K-0001"]
    assert replace(b["attempt"], {"K-0001": 1}, statement="PET.")["entry"]["version"] == 2

    # From another family: still one to read first, and the correction leaves it in the family it was written in.
    def from_soap(shown):
        return _ok(client.post(f"{API}/attempts/{c['attempt']}/knowledge/K-0001/replace", headers=H, json={
            "version": 2, "entry": {"statement": "rPET.", "scope": {"family": "Soap", "material": "PET"}},
            "reason": "The bottles are recycled.", "shown": [{"id": k, "version": v} for k, v in shown.items()]}))

    unread = from_soap({"K-0002": 1})
    assert unread["code"] == "knowledge_unread" and [e["id"] for e in unread["entries"]] == ["K-0001"]
    corrected = from_soap({"K-0002": 1, "K-0001": 2})["entry"]
    assert corrected["scope"]["family"] == "Shampoo" and corrected["scope"]["material"] == "PET"


def test_the_unread_entries_come_closest_first_and_the_rest_at_the_next_call(client, project, monkeypatch):
    from prism_lca.orchestration import knowledge

    pid, ids = _setup(client, family=None)  # no family: its entries hold for every family, and so does its scope
    monkeypatch.setattr(knowledge, "NAMED_CHARS", 0)
    a, b = _in_hand(client, pid, ids[:2])
    for n, topic in enumerate(("Pallet pattern", "Cap colour", "Label glue", "Bottle mass and material")):
        _write(client, a["attempt"], topic=topic, statement=f"Entry {n}.")
    with store.reading() as conn:
        sizes = [len(json.dumps(knowledge.brief(r), ensure_ascii=False)) for r in conn.execute("SELECT * FROM knowledge")]
    room = sum(sizes) - 1  # all but one of the four
    out = _write(client, b["attempt"], topic="Container weight for 250 ml", statement="Bottle mass 40 g, HDPE material.",
                 shown={}, room=room)
    assert out["code"] == "knowledge_unread" and out["entries"][0]["id"] == "K-0004"  # the closest in words
    assert len(out["entries"]) == 3 and all("statement" in e for e in out["entries"])
    assert out["refused"].endswith("1 more are named at your next call.")
    shown = {e["id"]: e["version"] for e in out["entries"]}
    rest = _write(client, b["attempt"], topic="Container weight for 250 ml", statement="Bottle mass 40 g, HDPE material.",
                  shown=shown)
    assert [e["id"] for e in rest["entries"]] == sorted({"K-0001", "K-0002", "K-0003", "K-0004"} - set(shown))
    shown.update({e["id"]: e["version"] for e in rest["entries"]})
    # With room for them, all come in one answer.
    whole = _write(client, b["attempt"], topic="Container weight for 250 ml", statement="Bottle mass 40 g.", shown={})
    assert len(whole["entries"]) == 4 and whole["refused"].endswith("Otherwise send this call again.")
    assert _write(client, b["attempt"], topic="Container weight for 250 ml",
                  statement="Bottle mass 40 g, HDPE material.", shown=shown)["entry"]["id"] == "K-0005"


def test_a_refusal_names_no_more_entries_than_fit_one_answer(client, project):
    from prism_lca.orchestration import knowledge

    pid, ids = _setup(client)
    a, b = _in_hand(client, pid, ids[:2])
    long = "Long statement. " * 120  # about 1 900 characters, near the bound of a statement
    for topic in ("Pallet pattern", "Cap colour", "Label glue"):
        _write(client, a["attempt"], topic=topic, statement=long, shown={})
    # A key is bounded when it is written, so that every entry fits an answer on its own.
    keyed = _write(client, a["attempt"], topic="Fill level", statement="95 %.", key="x" * 300, value=0.95,
                   unit="1", shown={})["entry"]
    assert len(keyed["key"]) == knowledge.MAX_KEY
    room = 2000  # one long entry fits, never two
    first = _write(client, b["attempt"], topic="Transport", statement="Lorry.", shown={}, room=room)
    assert first["code"] == "knowledge_unread" and len(first["entries"]) == 1
    assert first["refused"].endswith("3 more are named at your next call.")
    seen = {e["id"]: e["version"] for e in first["entries"]}
    while (out := _write(client, b["attempt"], topic="Transport", statement="Lorry.", shown=seen,
                        room=room)).get("refused"):
        seen.update({e["id"]: e["version"] for e in out["entries"]})
    assert out["entry"]["id"] == "K-0005" and len(seen) == 4


@pytest.mark.parametrize(("entry", "code"), [
    ({"topic": "Bottle mass", "statement": "40 g.", "value": 0.04, "unit": "kg"}, "knowledge_invalid"),  # no key
    ({"topic": "Bottle mass", "statement": "40 g.", "estimated": "yes"}, "knowledge_invalid"),
    ({"topic": "{name} formulation", "statement": "Mild."}, "knowledge_product_specific"),
])
def test_an_entry_says_what_it_rests_on_and_holds_for_more_than_one_product(client, project, entry, code):
    pid, ids = _setup(client)
    (a,) = _in_hand(client, pid, ids[:1])
    entry = {**entry, "topic": entry["topic"].replace("{name}", a["task"]["product_name"])}
    if "estimated" not in entry:
        entry = {**entry, "estimated": True}
    r = _ok(client.post(f"{API}/attempts/{a['attempt']}/knowledge",
                        json={"entry": {"basis": "A source.", **entry}, "shown": []}, headers=H))
    assert r["code"] == code


def test_a_correction_names_the_models_that_used_the_entry_and_leaves_the_published_ones_stale(client, project):
    pid, ids = _setup(client)
    a, b, c = _in_hand(client, pid, ids)
    entry = _write(client, a["attempt"], topic="Bottle material", statement="HDPE.")["entry"]
    _ok(client.post(f"{API}/attempts/{b['attempt']}/knowledge/K-0001/apply", json={"version": 1, "how": "bottle"},
                    headers=H))
    assert _publish(client, a)["binding_state"] == "needs_review"
    # A correction names the version it read: an older one is refused with the entry as it is now.
    corrected = _ok(client.post(f"{API}/attempts/{c['attempt']}/knowledge/K-0001/replace",
                                json={"version": 1, "entry": {"statement": "PET."}, "reason": "The label says PET.",
                                      "shown": read_all()},
                                headers=H))
    assert corrected["entry"]["version"] == 2 and corrected["entry"]["topic"] == "Bottle material"
    affected = {m["database"]: m["state"] for m in corrected["affected"]}
    assert affected == {"Model 0": "stale", "Model 1": "incomplete"}
    late = _ok(client.post(f"{API}/attempts/{b['attempt']}/knowledge/K-0001/replace",
                           json={"version": entry["version"], "entry": {"statement": "Glass."}, "reason": "x",
                                 "shown": read_all()},
                           headers=H))
    assert late["code"] == "knowledge_moved_on" and late["entries"][0]["version"] == 2
    # The model built on v1 while it was corrected is stale the moment it is published, with the reason.
    published = _publish(client, b)
    assert published["binding_state"] == "stale" and "knowledge K-0001" in published["changed"]
    listed = {p["model"]["database"]: p["model"] for p in products(client, pid) if p["model"]}
    assert "K-0001" in listed["Model 0"]["stale_reason"] and "knowledge K-0001" in listed["Model 1"]["stale_reason"]
    # The entry's page: its history and every model that used it.
    detail = _ok(client.get(f"{API}/knowledge/K-0001", headers=H))
    assert [v["version"] for v in detail["history"]] == [2, 1] and detail["history"][0]["reason"] == "The label says PET."
    assert {m["database"] for m in detail["models"]} == {"Model 0", "Model 1", "Model 2"}


def test_a_worker_sees_on_every_entry_how_many_other_products_a_correction_would_reach(client, project):
    pid, ids = _setup(client)
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": ids[-1:], "family": "Soap", "state": "confirmed"}, headers=H))
    a, b, soap = _in_hand(client, pid, ids)

    def reach(held) -> dict:
        found = _ok(client.get(f"{API}/tasks/{held['task']['id']}/knowledge?query=bottle", headers=H))["entries"]
        briefed = _ok(client.get(f"{API}/tasks/{held['task']['id']}/briefing", headers=H))["knowledge"]
        shown = {e["id"]: e["used_by"] for e in found}
        assert {e["id"]: e["used_by"] for e in briefed} == shown  # the briefing says what the search says
        return shown

    # The writer's own model is not among those a correction sends back; the family's products are what it is of.
    own = _write(client, a["attempt"], topic="Bottle material", statement="The bottle is HDPE.")["entry"]
    assert own["used_by"] == "0 of 3 products"  # nobody has said yet that it does not concern the soap
    assert "written_in" not in own
    _ok(client.post(f"{API}/knowledge/K-0001/families", headers=H,
                    json={"version": 1, "families": ["Soap"], "concerns": False}))
    everyone = _write(client, soap["attempt"], topic="Transport to stores", statement="Bottle by lorry, 300 km.")["entry"]
    assert everyone["used_by"] == "0 of 3 products"
    assert reach(a) == {"K-0001": "0 of 2 products", "K-0002": "1 of 3 products"}
    assert reach(b) == {"K-0001": "1 of 2 products", "K-0002": "1 of 3 products"}
    # A refusal names it too, and says what is no correction; so does a question that is settled.
    refused = _write(client, b["attempt"], topic="Bottle material", statement="PET.")
    assert refused["code"] == "knowledge_exists" and refused["entries"][0]["used_by"] == "1 of 2 products"
    assert "record what holds here with assume" in refused["refused"]
    settled = _ok(client.post(f"{API}/attempts/{b['attempt']}/claims", json={"topic": "Bottle material"}, headers=H))
    assert settled["entry"]["used_by"] == "1 of 2 products"
    # A person's refusal carries neither: they write for no one product.
    person = _ok(client.post(f"{API}/portfolios/{pid}/knowledge", json={"entry": {
        "topic": "Bottle material", "statement": "PET.", "basis": "x", "estimated": True,
        "scope": {"family": "Shampoo"}}}, headers=H))
    assert "assume" not in person["refused"] and "used_by" not in person["entries"][0]
    # A correction reaches exactly the models counted before it.
    out = _ok(client.post(f"{API}/attempts/{b['attempt']}/knowledge/K-0001/replace",
                          json={"version": 1, "entry": {"statement": "The bottle is PET."}, "reason": "The label.",
                                "shown": read_all()}, headers=H))
    assert [m["database"] for m in out["affected"]] == ["Model 0"] and out["entry"]["used_by"] == "1 of 3 products"
    # Corrected, the entry is unsorted again; a person decides anew.
    _ok(client.post(f"{API}/knowledge/K-0001/families", headers=H,
                    json={"version": 2, "families": ["Soap"], "concerns": False}))
    # A product that moved to another family still uses the entry: it counts in both numbers, never "2 of 1".
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": ids[:1], "family": "Soap", "state": "confirmed"}, headers=H))
    assert reach(b)["K-0001"] == "1 of 2 products"


def test_an_assumption_resting_on_an_entry_uses_it_and_a_correction_names_its_model(client, project):
    pid, ids = _setup(client)
    a, b = _in_hand(client, pid, ids[:2])
    _write(client, a["attempt"], topic="Bottle material", statement="HDPE.")

    def assume(ref):
        return client.post(f"{API}/attempts/{b['attempt']}/assumptions", headers=H, json={
            "target": {"kind": "process", "database": b["database"], "code": "p1"}, "statement": "The bottle is HDPE.",
            "basis": "The family's entry.", "knowledge_id": ref})

    # Named in an assumption alone, without apply: still a use of the version in force.
    assert assume("K-0001").status_code == 200
    corrected = _ok(client.post(f"{API}/attempts/{a['attempt']}/knowledge/K-0001/replace",
                                json={"version": 1, "entry": {"statement": "PET."}, "reason": "Label.", "shown": read_all()},
                                headers=H))
    # The writer's own model used v1 too, and is on v2 now: it is not among the models the correction names.
    assert {m["database"] for m in corrected["affected"]} == {b["database"]}
    # The same call again keeps the version it used then; a version named that has moved on is refused.
    assert assume("K-0001").status_code == 200
    detail = _ok(client.get(f"{API}/knowledge/K-0001", headers=H))
    assert {m["database"]: m["version"] for m in detail["models"]}[b["database"]] == 1
    moved = assume("K-0001 v1")
    assert moved.status_code == 400 and moved.json()["error"]["code"] == "knowledge_moved_on"
    # An entry that is not there is said, not silently written into the model.
    missing = assume("K-0099")
    assert missing.status_code == 400 and "no knowledge entry K-0099" in missing.json()["error"]["message"]
    assert assume("the bottle entry").json()["error"]["code"] == "knowledge_not_found"


def test_an_assumption_on_an_entry_waits_for_the_bound_model_and_then_records_the_use(client, project):
    pid, ids = _setup(client)
    (a,) = _in_hand(client, pid, ids[:1])
    _write(client, a["attempt"], topic="Bottle material", statement="HDPE.")
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids[1:2]}, headers=H))["run"]
    task = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
    attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts",
                              json={"lease": task["lease"], "turn_id": "t-late", "chat_id": "c-late"}, headers=H))["id"]
    call = {"target": {"kind": "process", "database": "Late", "code": "p1"}, "statement": "The bottle is HDPE.",
            "basis": "The family's entry.", "knowledge_id": "K-0001"}
    early = client.post(f"{API}/attempts/{attempt}/assumptions", json=call, headers=H)
    assert early.status_code == 400 and early.json()["error"]["code"] == "binding_missing"
    _ok(client.post("/api/v1/databases/foreground", json={"name": "Late", "birth": "op-late"}, headers=H))
    _ok(client.post(f"{API}/tasks/{task['id']}/bind", json={"lease": task["lease"], "database": "Late",
                                                            "birth": "op-late"}, headers=H))
    _ok(client.post(f"{API}/attempts/{attempt}/assumptions", json=call, headers=H))
    assert "Late" in {m["database"] for m in _ok(client.get(f"{API}/knowledge/K-0001", headers=H))["models"]}


def test_a_question_one_worker_claimed_is_not_researched_twice(client, project):
    pid, ids = _setup(client)
    a, b = _in_hand(client, pid, ids[:2])
    claim = {"topic": "Transport distance to stores"}
    assert _ok(client.post(f"{API}/attempts/{a['attempt']}/claims", json=claim, headers=H))["state"] == "yours"
    held = _ok(client.post(f"{API}/attempts/{b['attempt']}/claims", json=claim, headers=H))
    assert held["state"] == "held" and held["by"] == a["task"]["product_name"] and held["until"]
    # The holder's attempt ends without an answer: the question is free again.
    _ok(client.post(f"{API}/attempts/{a['attempt']}/end", json={"outcome": "answered", "cost_usd": 0}, headers=H))
    assert _ok(client.post(f"{API}/attempts/{b['attempt']}/claims", json=claim, headers=H))["state"] == "yours"
    _write(client, b["attempt"], topic="Transport distance to stores", statement="300 km by lorry.")
    settled = _ok(client.post(f"{API}/attempts/{b['attempt']}/claims", json=claim, headers=H))
    assert settled["state"] == "settled" and settled["entry"]["id"] == "K-0001"


def test_a_person_reads_corrects_and_withdraws_entries_and_sees_what_workers_added(client, project):
    pid, ids = _setup(client)
    (a,) = _in_hand(client, pid, ids[:1])
    # A follower's entry waits in its own group until a person has seen it.
    with store.writing() as conn:
        conn.execute("UPDATE task SET role = 'follower' WHERE id = ?", (a["task"]["id"],))
    _write(client, a["attempt"], topic="Cap material", statement="PP.")
    group = _ok(client.get(f"{API}/portfolios/{pid}/knowledge", params={"group": "unseen"}, headers=H))["entries"]
    assert [e["id"] for e in group] == ["K-0001"] and group[0]["author"]["role"] == "follower"
    _ok(client.post(f"{API}/portfolios/{pid}/knowledge/seen", json={"ids": ["K-0001"]}, headers=H))
    assert _ok(client.get(f"{API}/portfolios/{pid}/knowledge", params={"group": "unseen"}, headers=H))["entries"] == []
    # A person's own entry, then a refused duplicate, a correction and a withdrawal.
    mine = _ok(client.post(f"{API}/portfolios/{pid}/knowledge",
                           json={"entry": {"topic": "Electricity mix", "statement": "Country of sale.",
                                           "basis": "Profile.", "estimated": False, "scope": {"family": "all"}}},
                           headers=H))["entry"]
    assert mine["scope"]["family"] == "" and mine["seen"] is True
    again = _ok(client.post(f"{API}/portfolios/{pid}/knowledge",
                            json={"entry": {"topic": "Electricity mix", "statement": "Other.", "basis": "x",
                                            "estimated": False, "scope": {"family": "all"}}}, headers=H))
    assert again["code"] == "knowledge_exists"
    typo = _ok(client.post(f"{API}/portfolios/{pid}/knowledge",
                           json={"entry": {"topic": "Bottle colour", "statement": "White.", "basis": "x",
                                           "estimated": False, "scope": {"family": "Shampooo"}}}, headers=H))
    assert typo["refused"].endswith('Its families: "Shampoo". Name one of them, or none for every family.')
    withdrawn = _ok(client.post(f"{API}/knowledge/K-0001/withdraw", json={"version": 1, "reason": "No cap."},
                                headers=H))
    assert withdrawn["entry"]["state"] == "withdrawn" and [m["database"] for m in withdrawn["affected"]] == ["Model 0"]
    # A withdrawn entry is not applied any more.
    refused = _ok(client.post(f"{API}/attempts/{a['attempt']}/knowledge/K-0001/apply", json={"version": 2},
                              headers=H))
    assert refused["code"] == "knowledge_withdrawn"
    # The worker's search finds what holds for its family, general entries included.
    found = _ok(client.get(f"{API}/tasks/{a['task']['id']}/knowledge", params={"query": "electricity"}, headers=H))
    assert [e["id"] for e in found["entries"]] == [mine["id"]]


def test_while_a_run_holds_the_workspace_a_person_does_not_change_the_knowledge(client, project):
    pid, _ = _setup(client)
    reservation.acquire("Autumn")
    r = client.post(f"{API}/portfolios/{pid}/knowledge",
                    json={"entry": {"topic": "x", "statement": "y", "basis": "z", "estimated": True}}, headers=H)
    assert r.status_code == 423 and r.json()["error"]["code"] == "workspace_reserved"


def test_a_worker_reaches_no_other_portfolios_entries(client, project):
    pid, ids = _setup(client)
    other = portfolio(client, "Other")
    _ok(client.post(f"{API}/portfolios/{other}/knowledge",
                    json={"entry": {"topic": "Foreign", "statement": "Not yours.", "basis": "b", "estimated": True}},
                    headers=H))
    foreign = _ok(client.get(f"{API}/portfolios/{other}/knowledge", headers=H))["entries"][0]
    (a,) = _in_hand(client, pid, ids[:1])
    for path, body in (("apply", {"version": foreign["version"]}),
                       ("replace", {"version": foreign["version"], "entry": {"statement": "Mine."}, "reason": "r",
                                    "shown": []})):
        out = _ok(client.post(f"{API}/attempts/{a['attempt']}/knowledge/{foreign['id']}/{path}", json=body,
                              headers=H))
        assert out["code"] == "knowledge_not_found" and out["entries"] == []
    assert _ok(client.get(f"{API}/knowledge/{foreign['id']}", headers=H))["statement"] == "Not yours."


def test_similar_entries_over_several_answers_are_written_past_by_following_each_refusal(client, project):
    import re

    pid, ids = _setup(client)
    a, b = _in_hand(client, pid, ids[:2])
    named: list[str] = []
    for kind in ("bottles", "sachets", "refills"):
        named.append(_write(client, a["attempt"], topic=f"Water share shampoo {kind}", statement="About 80 %.",
                            distinct_from=list(named))["entry"]["id"])
    distinct: list[str] = []
    for _ in range(3):
        out = _write(client, b["attempt"], topic="Water share shampoo travel sizes", statement="About 85 %.",
                     distinct_from=distinct, room=1000)  # two of them fit
        if "entry" in out:
            break
        assert out["code"] == "knowledge_similar"
        # Done as the refusal says, word for word: the ids it asks for keep those named before.
        distinct = re.search(r"distinct_from: \[([^\]]*)\]", out["refused"]).group(1).split(", ")
    assert out["entry"]["id"] == "K-0004" and distinct == named
    # The ids asked for add up over the answers; the route takes more than one answer's worth.
    many = [f"K-{n:04d}" for n in range(1, 31)]
    assert "entry" in _write(client, b["attempt"], topic="Pallet pattern", statement="Euro pallet.", distinct_from=many)

