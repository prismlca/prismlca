"""The review of what a batch run built (orchestration/review.py, accepting.py, decisions.py, results.py):
published models keep their results and the signals their priority is scored from; the queue lists the red,
the confident but odd, the canaries and a stable sample; a person accepts only what is still what was published;
one answer settles a group of decision needs and sends the waiting products on; the results export as a table."""
from __future__ import annotations

import base64
import csv
import io

import pytest
from test_orchestration_import import API, H, portfolio, products, run_import, xlsx

from prism_lca.engine import reservation
from prism_lca.orchestration import results_export, store
from prism_lca.orchestration import review as review_module

HEADER = ["Article no", "Name", "Brand", "Category", "Volume (ml)"]
GWP = ["IPCC 2021", "climate change", "GWP 100a"]
WATER = ["AWARE", "water use"]


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def _setup(client, rows) -> tuple[str, dict[str, str]]:
    pid = portfolio(client)
    run_import(client, pid, xlsx(rows, HEADER))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile",
                    json={"body": dict(cur["body"], background={"database": ""}, pilots_per_family=0)}, headers=H))
    by_name = {p["name"]: p["id"] for p in products(client, pid)}
    for family in ("Shampoo", "Hand soap"):
        ids = [i for n, i in by_name.items() if n.startswith(family)]
        if ids:
            _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                            json={"product_ids": ids, "family": family, "state": "confirmed"}, headers=H))
    return pid, by_name


def _signals(score, *, errors=0, open_findings=0, assumptions=None, unit="unit", amount=1):
    return {
        "health": {"errors": errors, "warnings": 0},
        "review": {"findings": open_findings, "open": [{"id": f"F{i}", "finding": "x"} for i in range(open_findings)]},
        "reference": {"code": "ref", "amount": amount, "unit": unit, "name": "product"},
        "results": [{"method": GWP, "score": score, "unit": "kg CO2-Eq"},
                    {"method": WATER, "score": score * 10, "unit": "m3"}],
        "lead": GWP,
        "assumptions": assumptions or [],
    }


def _start(client, task, name=None) -> tuple[str, str]:
    name = name or f"{task['product_name']} model"
    birth = f"op-{task['id'][:12]}"
    _ok(client.post("/api/v1/databases/foreground", json={"name": name, "birth": birth}, headers=H))
    _ok(client.post(f"{API}/tasks/{task['id']}/bind", json={"lease": task["lease"], "database": name, "birth": birth},
                    headers=H))
    attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts",
                              json={"lease": task["lease"], "turn_id": f"t-{task['id'][:12]}-{task['lease']}",
                                    "chat_id": f"chat-{task['id'][:6]}"}, headers=H))["id"]
    return name, attempt


def _end(client, task, attempt, status, self_score=70):
    _ok(client.post(f"{API}/attempts/{attempt}/finish",
                    json={"status": status, "summary": "built", "self_score": self_score, "self_reason": "ok"},
                    headers=H))
    _ok(client.post(f"{API}/attempts/{attempt}/end", json={"outcome": "answered", "cost_usd": 0.3}, headers=H))
    return _ok(client.post(f"{API}/tasks/{task['id']}/after-turn", json={"lease": task["lease"], "attempt_id": attempt},
                           headers=H))


def _publish(client, task, attempt, signals):
    held = reservation.acquire("Autumn")
    try:
        return _ok(client.post(f"{API}/tasks/{task['id']}/publish",
                               json={"lease": task["lease"], "attempt_id": attempt, "report": {"passed": True},
                                     "signals": signals}, headers={**H, "X-Prism-Reservation": held["token"]}))
    finally:
        reservation.release(held["token"])


def _build_all(client, pid, ids, signals_of, self_of=lambda name: 70) -> dict[str, dict]:
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids, "title": "Autumn"},
                          headers=H))["run"]
    built = {}
    while True:
        task = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
        if task is None:
            break
        name, attempt = _start(client, task)
        _end(client, task, attempt, "done", self_of(task["product_name"]))
        _publish(client, task, attempt, signals_of(task["product_name"]))
        built[task["product_name"]] = {"database": name, "task": task, "attempt": attempt}
    return built


def _queue(client, pid):
    return _ok(client.get(f"{API}/portfolios/{pid}/review", headers=H))


def _binding(client, task_id):
    return _ok(client.get(f"{API}/tasks/{task_id}/binding", headers=H))["binding"]


SHAMPOOS = [[f"S-{i}", f"Shampoo {i}", "Kleen", "Hair care", 250] for i in range(1, 10)]


def test_published_models_keep_their_results_and_the_queue_scores_them(client, project):
    rows = SHAMPOOS + [["S-X", "Shampoo Travel", "Kleen", "Hair care", None]]
    pid, by_name = _setup(client, rows)

    def signals(name):
        if name == "Shampoo 9":
            return _signals(3.0)          # 12 per litre against 1.0: an outlier by more than a factor of ten
        if name == "Shampoo 8":
            return _signals(0.25, errors=1, open_findings=2)
        return _signals(0.25)

    # The sample draws a model of the family by a hash of its product id, and the ids are new on every run: the
    # doubter is a green model the hash does not draw, so it enters the sample as doubted.
    first = min(by_name, key=lambda n: review_module._rank({"product_id": by_name[n]}))
    doubter = "Shampoo 3" if first == "Shampoo 1" else "Shampoo 1"
    built = _build_all(client, pid, list(by_name.values()), signals,
                       self_of=lambda n: 90 if n in ("Shampoo 9", "Shampoo 8") else 35 if n == doubter else 70)
    with store.reading() as conn:
        rows_ = conn.execute("SELECT method, score, fingerprint FROM idx_result WHERE model = ?",
                             (built["Shampoo 2"]["database"],)).fetchall()
    assert len(rows_) == 2 and {r["score"] for r in rows_} == {0.25, 2.5}
    assert rows_[0]["fingerprint"] == _binding(client, built["Shampoo 2"]["task"]["id"])["fingerprint"]

    scores = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"]
    outlier = scores[by_name["Shampoo 9"]]
    assert outlier["light"] == "yellow" and outlier["priority"] == 30
    assert "family's median" in outlier["reasons"][0]["detail"]
    assert scores[by_name["Shampoo 8"]]["priority"] == 25 + 16 and scores[by_name["Shampoo 8"]]["light"] == "yellow"
    # No volume in the product data: the amount is estimated, and nothing to compare per litre.
    travel = scores[by_name["Shampoo Travel"]]
    assert travel["priority"] == 15 and travel["reasons"][0]["signal"] == "mass" and travel["per_quantity"] is None
    assert scores[by_name["Shampoo 2"]]["light"] == "green"

    q = _queue(client, pid)
    assert q["thresholds"] == {"red": 75, "yellow": 25} and q["lead"] == GWP
    assert q["groups"]["red"] == []
    # Confident but odd needs a priority of 50 too: Shampoo 9 (30) and Shampoo 8 (41) stay out, though sure of
    # themselves.
    assert q["groups"]["odd"] == []
    sample = q["groups"]["sample"]
    # 5 % of the family, at least one, drawn by a fixed hash; plus the green model whose worker doubted it.
    assert any(s["name"] == doubter and s["sampled"] == "doubted" for s in sample)
    drawn = [s for s in sample if s["sampled"] == "drawn"]
    assert [s["name"] for s in drawn] == [first] and _queue(client, pid)["groups"]["sample"] == sample  # stable on a second read
    # Every other yellow model waiting is listed too, weightiest first, so none is out of sight.
    shown = {s["name"] for s in sample}
    assert [y["name"] for y in q["groups"]["yellow"]] == [n for n in ("Shampoo 8", "Shampoo 9") if n not in shown]


def test_confident_but_odd_and_red_models_head_the_queue(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:3])

    def signals(name):
        return {"Shampoo 1": _signals(0.25, errors=2, open_findings=1),   # 50 + 8 = 58: yellow, but odd
                "Shampoo 2": {**_signals(0.25, errors=2, open_findings=3),          # 50 + 24 + 5 = 79: red
                              "deviations": ["Secondary packaging left out"]}}.get(name, _signals(0.25))

    _build_all(client, pid, list(by_name.values()), signals, self_of=lambda n: 85)
    q = _queue(client, pid)
    assert [r["name"] for r in q["groups"]["red"]] == ["Shampoo 2"] and q["groups"]["red"][0]["confident_but_odd"]
    assert [r["name"] for r in q["groups"]["odd"]] == ["Shampoo 1"]


def test_the_thresholds_change_the_light_and_outdate_no_model(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:1])
    built = _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25, open_findings=3))
    assert _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"][by_name["Shampoo 1"]]["light"] == "green"
    _ok(client.put(f"{API}/portfolios/{pid}/review-settings", json={"red": 40, "yellow": 20}, headers=H))
    assert _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"][by_name["Shampoo 1"]]["light"] == "yellow"
    assert _binding(client, built["Shampoo 1"]["task"]["id"])["state"] == "needs_review"
    assert client.put(f"{API}/portfolios/{pid}/review-settings", json={"red": 20, "yellow": 30},
                      headers=H).status_code == 400


def test_near_duplicates_apart_are_flagged_on_both(client, project):
    pid, by_name = _setup(client, [["S-1", "Shampoo Mild 250", "K", "Hair care", 250],
                                   ["S-2", "Shampoo Mild 500", "K", "Hair care", 500]])
    with store.writing() as conn:
        conn.execute("UPDATE product SET near_duplicate_of = ? WHERE id = ?",
                     (by_name["Shampoo Mild 250"], by_name["Shampoo Mild 500"]))
    # Per litre: 1.0 and 2.0 — twice as much for the same product in another size.
    _build_all(client, pid, list(by_name.values()),
               lambda n: _signals(0.25) if n.endswith("250") else _signals(1.0))
    scores = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"]
    for name in by_name:
        assert [r["signal"] for r in scores[by_name[name]]["reasons"]] == ["near_duplicate"]


def test_an_assumption_weighs_by_its_share_at_the_entry_version_the_model_used(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:1])
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(by_name.values()),
                                                                "title": "Autumn"}, headers=H))["run"]
    task = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
    name, attempt = _start(client, task)
    a = _ok(client.post(f"{API}/attempts/{attempt}/assumptions",
                        json={"target": {"kind": "process", "database": name, "code": "p1"},
                              "statement": "Water share 90 %", "basis": "Typical INCI."}, headers=H))
    _end(client, task, attempt, "done")
    _publish(client, task, attempt, _signals(0.25, assumptions=[{"id": a["id"], "share": 0.5},
                                                                {"id": "A-nothere", "share": 1.0}]))
    reasons = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"][by_name["Shampoo 1"]]["reasons"]
    # One assumption of the records (the unknown id is dropped), half the lead result, an estimate: 20.
    assert [(r["signal"], r["points"]) for r in reasons] == [("assumptions", 20)]


def test_accepting_needs_the_model_as_it_was_published(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:3])
    built = _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    one = _binding(client, built["Shampoo 1"]["task"]["id"])
    out = _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": [one["id"]]}, headers=H))
    assert out["accepted"] == 1
    assert _binding(client, built["Shampoo 1"]["task"]["id"])["state"] == "accepted"
    with store.reading() as conn:
        kept = conn.execute("SELECT score, accepted_by FROM accepted_result WHERE binding_id = ?", (one["id"],)).fetchall()
    assert {r["score"] for r in kept} == {0.25, 2.5} and kept[0]["accepted_by"] == "you"
    again = _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": [one["id"]]}, headers=H))
    assert again["accepted"] == 0 and "accepted already" in again["results"][0]["why"]

    # Changed after it was published: outdated, not accepted.
    two = _binding(client, built["Shampoo 2"]["task"]["id"])
    with store.writing() as conn:  # as if the model had changed: its fingerprint now is not the published one
        conn.execute("UPDATE binding SET fingerprint = 'was-something-else' WHERE id = ?", (two["id"],))
    out = _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": [two["id"]]}, headers=H))
    assert out["accepted"] == 0 and out["results"][0]["stale"] and "the model" in out["results"][0]["why"]
    assert _binding(client, built["Shampoo 2"]["task"]["id"])["state"] == "stale"

    # Accept all green: only what is still green, recorded as that action.
    three = _binding(client, built["Shampoo 3"]["task"]["id"])
    out = _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": [three["id"], two["id"]],
                                                                  "only_green": True}, headers=H))
    assert out["accepted"] == 1
    with store.reading() as conn:
        assert conn.execute("SELECT accepted_by FROM binding WHERE id = ?", (three["id"],)).fetchone()[0] == \
            "you (accept all green)"


def test_a_model_rebuilt_for_changed_product_data_can_be_accepted(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:1])
    built = _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    first = built["Shampoo 1"]
    with store.reading() as conn:
        source = conn.execute("SELECT id FROM source WHERE portfolio_id = ?", (pid,)).fetchone()[0]
    run_import(client, pid, xlsx([["S-1", "Shampoo 1", "Kleen", "Hair care", 300]], HEADER), source_id=source)
    bid = _binding(client, first["task"]["id"])["id"]
    out = _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": [bid]}, headers=H))
    assert out["accepted"] == 0 and "product data" in out["results"][0]["why"]

    # A later run builds it again in the same model, from the new product data.
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(by_name.values()),
                                                                "title": "Winter"}, headers=H))["run"]
    task = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
    _ok(client.post(f"{API}/tasks/{task['id']}/bind", json={"lease": task["lease"], "database": first["database"],
                                                            "birth": f"op-{first['task']['id'][:12]}"}, headers=H))
    attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts",
                              json={"lease": task["lease"], "turn_id": "t-winter", "chat_id": "c-winter"},
                              headers=H))["id"]
    _end(client, task, attempt, "done")
    _publish(client, task, attempt, _signals(0.3))
    assert _binding(client, task["id"])["state"] == "needs_review"
    out = _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": [bid]}, headers=H))
    assert out["accepted"] == 1, out


def test_accepting_is_refused_while_a_run_holds_the_workspace(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:1])
    built = _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    bid = _binding(client, built["Shampoo 1"]["task"]["id"])["id"]
    held = reservation.acquire("Autumn")
    try:
        r = client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": [bid]}, headers=H)
        assert r.status_code == 423
    finally:
        reservation.release(held["token"])


# -- decisions -------------------------------------------------------------------------------------------
def _need(client, attempt, question, **extra):
    return client.post(f"{API}/attempts/{attempt}/decisions",
                       json={"question": question, "affects": "packaging", "consequence": "GWP ~2 %",
                             "options": ["PP", "HDPE"], "info_needed": "a photo", **extra}, headers=H)


def test_one_answer_settles_a_group_and_reopens_the_run_that_ended(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:2])
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(by_name.values()),
                                                                "title": "Autumn"}, headers=H))["run"]
    t1 = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
    _, a1 = _start(client, t1)
    first = _ok(_need(client, a1, "Pump dispenser material: PP or HDPE?"))
    t2 = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
    _, a2 = _start(client, t2)
    similar = _need(client, a2, "Which pump dispenser material, HDPE or PP?")
    assert similar.status_code == 409 and similar.json()["error"]["code"] == "decision_similar"
    assert first["id"] in similar.json()["error"]["message"]
    joined = _ok(_need(client, a2, "Which pump dispenser material, HDPE or PP?", same_as=first["id"]))
    assert joined["group_id"] == first["id"]
    # A different choice is its own need once the worker says so.
    other = _ok(_need(client, a2, "Pump dispenser spring material?", distinct_from=[first["id"]]))
    assert other["group_id"] == other["id"]
    for t, a in ((t1, a1), (t2, a2)):
        assert _end(client, t, a, "waiting")["state"] == "waiting_for_decision"
    assert _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"] is None
    assert _ok(client.get(f"{API}/runs/{run['id']}", headers=H))["state"] == "done"

    groups = _queue(client, pid)["decisions"]
    pump = next(g for g in groups if g["group_id"] == first["id"])
    assert len(pump["products"]) == 2 and pump["options"] == ["PP", "HDPE"] and pump["runs"] == 1

    out = _ok(client.post(f"{API}/portfolios/{pid}/decisions/{first['id']}/answer",
                          json={"answer": "PP, as on most pump bottles.", "save_as_knowledge": True}, headers=H))
    assert sorted(out["answered"]) == sorted([first["id"], joined["id"]]) and out["became"].startswith("knowledge:K-")
    assert out["knowledge"]["author"]["kind"] == "person"
    # Shampoo 1 had nothing else open: it waits for Resume in its run, paused again for the answer.
    assert _ok(client.get(f"{API}/tasks/{t1['id']}", headers=H))["state"] == "interrupted"
    run_now = _ok(client.get(f"{API}/runs/{run['id']}", headers=H))
    assert run_now["state"] == "interrupted" and run_now["pause_rule"] == "decisions"
    # Shampoo 2 still has its spring question open.
    assert _ok(client.get(f"{API}/tasks/{t2['id']}", headers=H))["state"] == "waiting_for_decision"
    again = client.post(f"{API}/portfolios/{pid}/decisions/{first['id']}/answer", json={"answer": "HDPE"}, headers=H)
    assert again.status_code == 409

    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "running"}, headers=H))
    t1b = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
    prev = _ok(client.get(f"{API}/tasks/{t1b['id']}/briefing", headers=H))["previous_attempt"]
    assert prev["answers"][0]["answer"].startswith("PP")


def test_a_later_run_takes_the_open_questions_over(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:1])
    ids = list(by_name.values())
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids, "title": "Autumn"},
                          headers=H))["run"]
    t1 = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
    _, a1 = _start(client, t1)
    need = _ok(_need(client, a1, "Pump dispenser material: PP or HDPE?"))
    _end(client, t1, a1, "waiting")
    assert _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"] is None   # done

    later = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids, "title": "Winter"},
                            headers=H))["run"]
    old = _ok(client.get(f"{API}/tasks/{t1['id']}", headers=H))
    assert old["state"] == "cancelled" and "Winter" in old["note"]
    t2 = _ok(client.post(f"{API}/runs/{later['id']}/next", headers=H))["task"]
    prev = _ok(client.get(f"{API}/tasks/{t2['id']}/briefing", headers=H))["previous_attempt"]
    assert prev["open"] == [{"id": need["id"], "question": "Pump dispenser material: PP or HDPE?"}]
    a2 = _ok(client.post(f"{API}/tasks/{t2['id']}/attempts",
                         json={"lease": t2["lease"], "turn_id": "t-later", "chat_id": "c"}, headers=H))["id"]
    refused = client.post(f"{API}/attempts/{a2}/finish",
                          json={"status": "done", "summary": "x", "self_score": 50, "self_reason": "x"}, headers=H)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "finish_open_decision"
    _end(client, t2, a2, "waiting")
    _ok(client.post(f"{API}/portfolios/{pid}/decisions/{need['id']}/answer", json={"answer": "PP"}, headers=H))
    # The new task got the answer; the old one stays closed.
    assert _ok(client.get(f"{API}/tasks/{t2['id']}", headers=H))["state"] in ("interrupted", "queued")
    assert _ok(client.get(f"{API}/tasks/{t1['id']}", headers=H))["state"] == "cancelled"


# -- canaries and results ---------------------------------------------------------------------------------
def test_a_canary_is_checked_against_its_reference(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:2])
    canary = {"method": GWP, "value": 0.2, "unit": "kg CO2-Eq", "tolerance": 0.5, "source": "Published PCF"}
    _ok(client.put(f"{API}/products/{by_name['Shampoo 1']}/canary", json=canary, headers=H))
    _ok(client.put(f"{API}/products/{by_name['Shampoo 2']}/canary", json=dict(canary, value=0.1), headers=H))
    pending = _queue(client, pid)["groups"]["canaries"]
    assert {c["canary_check"]["state"] for c in pending} == {"not_built"}
    # The product panel reads it before anything is built, with the indicators a reference can be given for.
    before = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))
    assert before["scores"][by_name["Shampoo 1"]]["canary"]["source"] == "Published PCF"
    assert before["scores"][by_name["Shampoo 1"]]["binding_id"] is None
    # A family with no indicator ticked offers all of its indicators, as the run computes them.
    for name in ("water", "climate"):
        _ok(client.post("/api/v1/lcia/method", json={"family": "Mine", "name": name, "unit": "kg"}, headers=H))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": dict(cur["body"], method_family="Mine", methods=[])},
                    headers=H))
    offered = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["methods"]
    assert [m[0] for m in offered] == ["Mine", "Mine"]
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    checks = {c["name"]: c["canary_check"] for c in _queue(client, pid)["groups"]["canaries"]}
    assert checks["Shampoo 1"]["state"] == "within" and checks["Shampoo 2"]["state"] == "off"
    assert checks["Shampoo 2"]["off"] == pytest.approx(1.5)
    # The worker is never told: the briefing carries no canary.
    with store.reading() as conn:
        task_id = conn.execute("SELECT id FROM task WHERE product_id = ?", (by_name["Shampoo 2"],)).fetchone()[0]
    assert "canary" not in str(_ok(client.get(f"{API}/tasks/{task_id}/briefing", headers=H))).lower()
    assert client.put(f"{API}/products/{by_name['Shampoo 1']}/canary", json=dict(canary, value=0),
                      headers=H).status_code == 400
    _ok(client.delete(f"{API}/products/{by_name['Shampoo 1']}/canary", headers=H))
    assert [c["name"] for c in _queue(client, pid)["groups"]["canaries"]] == ["Shampoo 2"]


def test_a_canary_compares_one_piece_as_sold_whatever_the_models_reference(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:2])   # 250 ml each
    canary = {"method": GWP, "value": 0.25, "unit": "kg CO2-Eq", "tolerance": 0.1, "source": "Published PCF"}
    for name in by_name:
        _ok(client.put(f"{API}/products/{by_name[name]}/canary", json=canary, headers=H))
    # Shampoo 1 is modelled per litre (1.0 per l = 0.25 per 250 ml piece); Shampoo 2 per two pieces.
    _build_all(client, pid, list(by_name.values()),
               lambda n: _signals(1.0, unit="l", amount=1) if n == "Shampoo 1" else _signals(0.5, amount=2))
    checks = {c["name"]: c["canary_check"] for c in _queue(client, pid)["groups"]["canaries"]}
    assert checks["Shampoo 1"]["state"] == "within" and checks["Shampoo 1"]["built"] == pytest.approx(0.25)
    assert checks["Shampoo 2"]["state"] == "within" and checks["Shampoo 2"]["built"] == pytest.approx(0.25)


def test_the_results_table_shows_each_product_with_its_values_and_the_spread_per_family(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:2] + [["H-1", "Hand soap", "K", "Skin care", 300]])
    built = _build_all(client, pid, [by_name["Shampoo 1"], by_name["Shampoo 2"]], lambda n: _signals(0.25))
    bid = _binding(client, built["Shampoo 1"]["task"]["id"])["id"]
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": [bid]}, headers=H))

    table = _ok(client.get(f"{API}/portfolios/{pid}/results", headers=H))
    assert table["methods"] == [GWP, WATER]
    rows = {r["name"]: r for r in table["rows"]}
    assert rows["Shampoo 1"]["values"][table["method_keys"][0]]["origin"] == "accepted"
    assert rows["Shampoo 2"]["values"][table["method_keys"][0]]["origin"] == "published"
    assert rows["Hand soap"]["values"] == {} and "no model built yet" in rows["Hand soap"]["empty"]
    shampoo = next(f for f in table["families"] if f["family"] == "Shampoo")
    assert shampoo["per_l"] == {"n": 2, "min": 1.0, "median": 1.0, "max": 1.0}


def test_results_keep_the_latest_acceptance_and_the_background_they_were_calculated_against(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:1])
    built = _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    bid = _binding(client, built["Shampoo 1"]["task"]["id"])["id"]
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": [bid]}, headers=H))
    with store.writing() as conn:  # an earlier acceptance that had one more indicator
        conn.execute("INSERT INTO accepted_result (id, product_id, binding_id, model, scenario, demand, method, score, "
                     "unit, dependency, accepted_at, accepted_by) SELECT 'old', product_id, binding_id, model, '', "
                     "demand, '[\"Old\", \"indicator\"]', 9, 'x', dependency, '2000-01-01T18:00:00+00:00', 'you' "
                     "FROM accepted_result WHERE binding_id = ? LIMIT 1", (bid,))
    table = _ok(client.get(f"{API}/portfolios/{pid}/results", headers=H))
    assert ["Old", "indicator"] not in table["methods"]

    # The profile moves on to another background: the accepted result keeps the one it was calculated against.
    # (Written directly: the test workspace has no second background database to choose.)
    with store.writing() as conn:
        conn.execute("INSERT INTO profile_revision (id, portfolio_id, rev, body, created_at, created_by) SELECT "
                     "'newer', portfolio_id, rev + 1, json_set(body, '$.background.database', 'Newer background'), "
                     "created_at, created_by FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                     (pid,))
    out = _ok(client.get(f"{API}/portfolios/{pid}/results/export", params={"format": "csv"}, headers=H))
    lines = list(csv.reader(io.StringIO(base64.b64decode(out["base64"]).decode("utf-8"))))
    column = results_export.LONG_COLUMNS.index("background")
    assert _ok(client.get(f"{API}/portfolios/{pid}/results", headers=H))["background"] == "Newer background"
    assert {line[column] for line in lines[1:]} == {""}


def test_contents_declared_as_counts_are_compared_per_counted_unit(client, project):
    pid = portfolio(client)
    rows = [["W-1", "Detergent gel 20", "K", "Laundry", "20 Wl"],
            ["W-2", "Detergent gel 50", "K", "Laundry", "50 WL"]]
    run_import(client, pid, xlsx(rows, ["Article no", "Name", "Brand", "Category", "Content"]))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile",
                    json={"body": dict(cur["body"], background={"database": ""}, pilots_per_family=0)}, headers=H))
    by_name = {p["name"]: p["id"] for p in products(client, pid)}
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": list(by_name.values()), "family": "Detergent", "state": "confirmed"},
                    headers=H))
    with store.writing() as conn:
        conn.execute("UPDATE product SET near_duplicate_of = ? WHERE id = ?",
                     (by_name["Detergent gel 20"], by_name["Detergent gel 50"]))
    # Per wash load 0.04 against 0.06: the same gel, half as much again per wash in the larger pack.
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.8) if n.endswith("20") else _signals(3.0))
    scores = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"]
    small, large = scores[by_name["Detergent gel 20"]], scores[by_name["Detergent gel 50"]]
    assert small["per_quantity"] == {"value": pytest.approx(0.04), "basis": "Wl"}
    assert large["per_quantity"] == {"value": pytest.approx(0.06), "basis": "WL"}
    for s in (small, large):
        # The count says nothing about the mass: the amount is still the model's estimate.
        assert [r["signal"] for r in s["reasons"]] == ["mass", "near_duplicate"]
    assert "per Wl" in small["reasons"][1]["detail"]
    family = next(f for f in _ok(client.get(f"{API}/portfolios/{pid}/results", headers=H))["families"]
                  if f["family"] == "Detergent")
    assert family["per_kg"] is None and family["per_l"] is None
    assert family["per_count"] == [{"unit": "Wl", "n": 2, "min": pytest.approx(0.04), "median": pytest.approx(0.05),
                                    "max": pytest.approx(0.06)}]
    out = _ok(client.get(f"{API}/portfolios/{pid}/results/export", params={"format": "csv"}, headers=H))
    lines = list(csv.reader(io.StringIO(base64.b64decode(out["base64"]).decode("utf-8"))))
    basis = results_export.LONG_COLUMNS.index("quantity_basis")
    assert {line[basis] for line in lines[1:]} == {"Wl", "WL"}
