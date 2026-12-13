"""The knowledge base and claims of a portfolio (orchestration/knowledge.py, claims.py, worker_knowledge.py):
two products built at once never leave contradicting entries side by side, a correction names every model
that used the entry and leaves the published ones stale, and a question one worker researches is not
researched twice.
"""
from __future__ import annotations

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
    """Each product's task taken, its model created and bound, and an attempt running: ``{task, attempt}``."""
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids}, headers=H))["run"]
    out = []
    for n in range(len(ids)):
        task = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
        name, birth = f"Model {n}", f"op-k{n}"
        _ok(client.post("/api/v1/databases/foreground", json={"name": name, "birth": birth}, headers=H))
        _ok(client.post(f"{API}/tasks/{task['id']}/bind", json={"lease": task["lease"], "database": name,
                                                                "birth": birth}, headers=H))
        attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts",
                                  json={"lease": task["lease"], "turn_id": f"t-{n}", "chat_id": f"c{n}"}, headers=H))
        out.append({"task": task, "attempt": attempt["id"], "database": name, "run": run["id"]})
    return out


def _write(client, attempt, **entry) -> dict:
    distinct = entry.pop("distinct_from", [])
    base = {"basis": "Typical for the category.", "estimated": True}
    return _ok(client.post(f"{API}/attempts/{attempt}/knowledge",
                           json={"entry": {**base, **entry}, "distinct_from": distinct}, headers=H))


def _publish(client, held) -> dict:
    task, attempt = held["task"], held["attempt"]
    _ok(client.post(f"{API}/attempts/{attempt}/finish",
                    json={"status": "done", "summary": "built", "self_score": 70, "self_reason": "ok"}, headers=H))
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
    a, b = _in_hand(client, pid, ids[:2])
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
    # Another family's scope does not meet this one: no refusal. The family is named as the portfolio spells it.
    soap = _write(client, b["attempt"], topic="Water share of a shampoo", statement="Soap: 30 %.",
                  scope={"family": "soap"}, key="composition.water_fraction", value=0.3, unit="kg/kg")
    assert soap["entry"]["scope"]["family"] == "Soap"
    # A family no product has would hold for none: refused, with the families there are.
    nowhere = _write(client, b["attempt"], topic="Shampoo thickener", statement="Salt.", scope={"family": "Hair care"})
    assert nowhere["code"] == "knowledge_invalid"
    assert 'Its families: "Shampoo", "Soap"' in nowhere["refused"]
    # Each writer's model uses what it wrote.
    entries = {e["id"]: e for e in _ok(client.get(f"{API}/portfolios/{pid}/knowledge", headers=H))["entries"]}
    assert entries["K-0001"]["uses"] == 1 and entries["K-0002"]["uses"] == 1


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
                        json={"entry": {"basis": "A source.", **entry}}, headers=H))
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
                                json={"version": 1, "entry": {"statement": "PET."}, "reason": "The label says PET."},
                                headers=H))
    assert corrected["entry"]["version"] == 2 and corrected["entry"]["topic"] == "Bottle material"
    affected = {m["database"]: m["state"] for m in corrected["affected"]}
    assert affected == {"Model 0": "stale", "Model 1": "incomplete"}
    late = _ok(client.post(f"{API}/attempts/{b['attempt']}/knowledge/K-0001/replace",
                           json={"version": entry["version"], "entry": {"statement": "Glass."}, "reason": "x"},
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
                                json={"version": 1, "entry": {"statement": "PET."}, "reason": "Label."}, headers=H))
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
    group = _ok(client.get(f"{API}/portfolios/{pid}/knowledge", params={"group": "followers"}, headers=H))["entries"]
    assert [e["id"] for e in group] == ["K-0001"] and group[0]["author"]["role"] == "follower"
    _ok(client.post(f"{API}/portfolios/{pid}/knowledge/seen", json={"ids": ["K-0001"]}, headers=H))
    assert _ok(client.get(f"{API}/portfolios/{pid}/knowledge", params={"group": "followers"}, headers=H))["entries"] == []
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
                       ("replace", {"version": foreign["version"], "entry": {"statement": "Mine."}, "reason": "r"})):
        out = _ok(client.post(f"{API}/attempts/{a['attempt']}/knowledge/{foreign['id']}/{path}", json=body,
                              headers=H))
        assert out["code"] == "knowledge_not_found" and out["entries"] == []
    assert _ok(client.get(f"{API}/knowledge/{foreign['id']}", headers=H))["statement"] == "Not yours."
