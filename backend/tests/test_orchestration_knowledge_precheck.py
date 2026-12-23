"""The pre-check before a knowledge re-check (orchestration/knowledge_precheck.py): what a target's dossier holds, that a
verdict counts only for the state it was given for, that it is advice — nothing is left out because of it, except by a
person's click, and then only for that state —, and that each provider request is on record once."""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H
from test_orchestration_knowledge import _ok
from test_orchestration_knowledge_recheck import _entry, _published
from test_orchestration_work_orders import _order, _targets
from test_orchestration_work_orders import _setup as _order_setup

from prism_lca.engine import reservation
from prism_lca.orchestration import knowledge_precheck, knowledge_seen, store, work_orders
from prism_lca.orchestration.model_index import index


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


@pytest.fixture
def drafted(client, token, project):
    """A re-check of two shampoos with two open entries each, dry run made."""
    pid, ids = _order_setup(client, token)
    _published(ids, ("Shampoo Mild", "Shampoo Kids"))
    cap, pump = _entry(client, pid, "Cap material"), _entry(client, pid, "Pump weight")
    order = _ok(client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H))
    order = _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    return {"pid": pid, "ids": ids, "order": order["id"], "cap": cap, "pump": pump}


def _url(d, *rest) -> str:
    return "/".join([f"{API}/work-orders/{d['order']}/precheck", *rest])


def _dossier(client, d, name="Shampoo Mild") -> dict:
    return _ok(client.get(_url(d, d["ids"][name]), headers=H))


def _answer(d, entry, result, reason="Because.") -> dict:
    return {"id": d[entry], "version": 1, "result": result, "reason": reason}


def _save(client, d, answers, name="Shampoo Mild", cut=False, shown=None):
    shown = shown or _dossier(client, d, name)
    return client.post(_url(d, d["ids"][name]), headers=H, json={
        **{k: shown[k] for k in ("fingerprint", "revision", "family")},
        "model": "some/model", "cut": cut, "answers": answers})


def _order_now(client, d) -> dict:
    return _ok(client.get(f"{API}/work-orders/{d['order']}", headers=H))


def test_a_dossier_holds_the_product_the_model_and_the_open_entries(client, drafted):
    d = drafted
    out = _dossier(client, d)
    assert out["product"]["name"] == "Shampoo Mild" and out["family"] == "Shampoo" and out["model"] == "m-mild"
    assert [e["id"] for e in out["entries"]] == [d["cap"], d["pump"]]
    assert out["entries"][0]["statement"] == "Cap material holds." and out["cut"] is False
    inputs = [x for p in out["processes"] for x in p["exchanges"] if x["type"] == "technosphere"]
    assert {"comment", "code", "formula", "tags"} <= set(inputs[0])  # an assumption's block stands in a comment
    assert inputs and all(x["name"] and x["amount"] is not None and x["unit"] for x in inputs)


def test_verdicts_are_kept_shown_and_asked_once_and_leave_nothing_out(client, drafted):
    d = drafted
    waiting = _ok(client.get(_url(d), headers=H))
    assert waiting == {"portfolio_id": d["pid"], "products": [d["ids"]["Shampoo Mild"], d["ids"]["Shampoo Kids"]]}
    before = _order_now(client, d)
    assert before["precheck"] == {"nothing": 0, "work": 0, "open": 2, "left_out": 0, "can_leave_out": 0,
                                  "spent_usd": 0}
    assert _targets(before)["Shampoo Mild"]["precheck"] is None

    _ok(_save(client, d, [_answer(d, "cap", "satisfied"), _answer(d, "pump", "not_applicable", "No pump."),
                          {"id": "K-9999", "version": 1, "result": "needs_work"}]))
    # An entry the model did not answer is unclear, never settled.
    _ok(_save(client, d, [_answer(d, "cap", "satisfied")], name="Shampoo Kids"))
    order = _order_now(client, d)
    mild, kids = (_targets(order)[n]["precheck"] for n in ("Shampoo Mild", "Shampoo Kids"))
    assert [(v["id"], v["result"], v["reason"]) for v in mild] == [
        (d["cap"], "satisfied", "Because."), (d["pump"], "not_applicable", "No pump.")]
    assert [v["result"] for v in kids] == ["satisfied", "unclear"]
    assert order["precheck"] == {"nothing": 1, "work": 1, "open": 0, "left_out": 0, "can_leave_out": 1,
                                 "spent_usd": 0}
    assert _ok(client.get(_url(d), headers=H))["products"] == []
    page = _ok(client.get(f"{API}/work-orders/{d['order']}/targets", params={"precheck": "nothing"}, headers=H))
    assert [t["product_name"] for t in page["targets"]] == ["Shampoo Mild"] and page["total"] == 1

    # Advice: both models are still targets, with every entry, and nothing counts as seen.
    with store.reading() as conn:
        assert conn.execute("SELECT COUNT(*) FROM knowledge_seen").fetchone()[0] == 0
    preview = _ok(client.get(f"{API}/work-orders/{d['order']}/start-preview", headers=H))
    assert preview["agent"] == 2
    assert all(len(t["entries"]) == 2 for t in order["targets"])

    # A new dry run of the same state keeps them.
    again = _ok(client.post(f"{API}/work-orders/{d['order']}/dry-run", headers=H))
    assert again["precheck"]["nothing"] == 1


def _nothing_in_mild(client, d) -> None:
    _ok(_save(client, d, [_answer(d, "cap", "satisfied"), _answer(d, "pump", "not_applicable", "No pump.")]))
    _ok(_save(client, d, [_answer(d, "cap", "needs_work"), _answer(d, "pump", "satisfied")], name="Shampoo Kids"))


def _leave_out(client, d, out=True, name=None):
    return client.post(_url(d, "leave-out"), headers=H, json={"out": out, "product_id": d["ids"][name] if name else None})


def _agents(client, d) -> int:
    return _ok(client.get(f"{API}/work-orders/{d['order']}/start-preview", headers=H))["agent"]


def _start(client, d):
    held = reservation.acquire("Recheck")
    try:
        return client.post(f"{API}/work-orders/{d['order']}/start", json={"settings": {}},
                           headers={**H, "X-Prism-Reservation": held["token"]})
    finally:
        reservation.release(held["token"])


def _open_for(name: str) -> list[str]:
    with store.reading() as conn:
        binding = conn.execute("SELECT id FROM binding WHERE database = ?", (name,)).fetchone()[0]
        return [e["id"] for e in knowledge_seen.open_entries(conn, binding)]


def test_a_person_leaves_out_what_has_nothing_to_change_and_takes_it_back(client, drafted):
    d = drafted
    _nothing_in_mild(client, d)
    order = _ok(_leave_out(client, d))
    assert (order["precheck"]["left_out"], order["precheck"]["can_leave_out"]) == (1, 0)
    assert _targets(order)["Shampoo Mild"]["choice"] == {"kind": "precheck"}
    assert _targets(order)["Shampoo Kids"]["choice"] is None and _agents(client, d) == 1
    assert _open_for("m-mild") == [d["cap"], d["pump"]]  # nothing counts as seen before the start
    # A new dry run keeps it; taking it back hands the model to the worker again.
    order = _ok(client.post(f"{API}/work-orders/{d['order']}/dry-run", headers=H))
    assert order["precheck"]["left_out"] == 1
    order = _ok(_leave_out(client, d, out=False, name="Shampoo Mild"))
    assert (order["precheck"]["left_out"], order["precheck"]["can_leave_out"]) == (0, 1) and _agents(client, d) == 2
    r = _leave_out(client, d, name="Shampoo Kids")
    assert r.status_code == 409 and _agents(client, d) == 2


@pytest.fixture
def left_out(client, drafted):
    """The check started with one of its two models left out."""
    d = drafted
    _nothing_in_mild(client, d)
    _ok(_leave_out(client, d))
    d["started"] = _ok(_start(client, d))["order"]
    return d


def test_the_start_records_a_model_left_out_as_seen_by_the_pre_check(client, left_out):
    d = left_out
    mild, kids = (_targets(d["started"])[n]["task"] for n in ("Shampoo Mild", "Shampoo Kids"))
    assert (mild["state"], mild["outcome"]) == ("finished", "skipped") and "pre-check" in mild["note"]
    assert kids["state"] == "queued"
    assert _open_for("m-mild") == [] and _open_for("m-kids") == [d["cap"], d["pump"]]
    with store.reading() as conn:
        rows = [tuple(r) for r in conn.execute("SELECT knowledge_id, how, reason FROM knowledge_seen ORDER BY 1")]
    assert rows == [(d["cap"], "precheck", "Because."), (d["pump"], "precheck", "No pump.")]


@pytest.mark.parametrize("moved", ["model", "product", "family", "entry"])
def test_any_change_opens_the_entries_of_a_model_left_out_again(client, token, left_out, moved):
    d = left_out
    if moved == "model":
        _ok(client.post("/api/v1/params", json={"database": "m-mild", "name": "cap_mass", "amount": 0.004},
                        headers=token))
    elif moved == "entry":
        _ok(client.post(f"{API}/knowledge/{d['cap']}/replace", headers=H, json={
            "version": 1, "reason": "Measured.",
            "entry": {"kind": "convention", "topic": "Cap material", "statement": "Another holds."}}))
    else:
        if moved == "product":
            _newer_revision()
        with store.writing() as conn:
            conn.execute("UPDATE product SET current_revision_id = 'newer' WHERE id = ?" if moved == "product" else
                         "UPDATE product SET family_key = NULL WHERE id = ?", (d["ids"]["Shampoo Mild"],))
            if moved == "family":  # entries for every family stay open to it
                conn.execute("UPDATE knowledge SET family_key = NULL")
    # The next re-check's dry run finds the model again; it brings the model hashes up to date itself.
    order = _ok(client.post(f"{API}/portfolios/{d['pid']}/work-orders/knowledge", headers=H))
    order = _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    assert order["id"] != d["order"] and "m-mild" in {t["model"] for t in order["targets"]}
    assert _open_for("m-mild") == ([d["cap"]] if moved == "entry" else [d["cap"], d["pump"]])


def test_a_model_edited_while_the_start_is_under_way_comes_up_in_the_next_check(client, token, drafted, monkeypatch):
    d = drafted
    _nothing_in_mild(client, d)
    _ok(_leave_out(client, d))
    fresh = work_orders._check_fresh

    def edited_right_after(targets):
        fresh(targets)
        _ok(client.post("/api/v1/params", json={"database": "m-mild", "name": "cap_mass", "amount": 0.004},
                        headers=token))

    monkeypatch.setattr(work_orders, "_check_fresh", edited_right_after)
    # Started as the app does: the run takes the workspace only after this answer, so an edit can still land.
    started = _ok(client.post(f"{API}/work-orders/{d['order']}/start", json={"settings": {}}, headers=H))
    assert _targets(started["order"])["Shampoo Mild"]["task"]["outcome"] == "skipped"
    monkeypatch.undo()
    # The entries were recorded for the state the pre-check read, not for the one the edit left.
    order = _ok(client.post(f"{API}/portfolios/{d['pid']}/work-orders/knowledge", headers=H))
    order = _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    assert "m-mild" in {t["model"] for t in order["targets"]}


def test_a_stale_index_is_no_evidence_that_the_model_is_the_one_judged(client, left_out):
    assert _open_for("m-mild") == []
    with store.writing() as conn:
        index.mark_stale(conn, "m-mild")
    assert _open_for("m-mild") == [left_out["cap"], left_out["pump"]]


def test_a_model_with_newer_product_data_is_not_left_out(client, drafted):
    d = drafted
    _newer_revision()
    with store.writing() as conn:
        conn.execute("UPDATE product SET current_revision_id = 'newer' WHERE id = ?", (d["ids"]["Shampoo Mild"],))
    _nothing_in_mild(client, d)
    order = _order_now(client, d)
    assert (order["precheck"]["nothing"], order["precheck"]["can_leave_out"]) == (1, 0)


def test_the_start_refuses_when_an_entry_nobody_judged_is_open_for_a_model_left_out(client, drafted):
    d = drafted
    _nothing_in_mild(client, d)
    _ok(_leave_out(client, d))
    _entry(client, d["pid"], "Label glue")
    r = _start(client, d)
    assert r.status_code == 409 and r.json()["error"]["code"] == "dry_run_outdated"
    order = _ok(client.post(f"{API}/work-orders/{d['order']}/dry-run", headers=H))
    assert order["precheck"]["left_out"] == 0 and _agents(client, d) == 2


def test_what_a_worker_saw_takes_the_place_of_the_pre_checks_word(client, left_out):
    d = left_out
    with store.writing() as conn:
        binding = conn.execute("SELECT id FROM binding WHERE database = 'm-mild'").fetchone()[0]
        knowledge_seen.record(conn, binding, "t", "a", {d["cap"]: 1})
        row = conn.execute("SELECT how, fingerprint FROM knowledge_seen WHERE binding_id = ? AND knowledge_id = ?",
                           (binding, d["cap"])).fetchone()
    assert tuple(row) == ("shown", None)


@pytest.mark.parametrize("moved", [
    "UPDATE work_target SET fingerprint = 'other'",
    "UPDATE product SET current_revision_id = 'newer'",
    "UPDATE product SET family_key = 'Conditioner'",
    "UPDATE work_target SET entries = json_set(entries, '$[0].version', 2)",
])
def test_a_verdict_counts_only_for_the_state_it_was_given_for(client, drafted, moved):
    d = drafted
    _ok(_save(client, d, [_answer(d, "cap", "satisfied"), _answer(d, "pump", "satisfied")]))
    late = _dossier(client, d, "Shampoo Kids")
    _newer_revision()
    with store.writing() as conn:
        conn.execute(moved)
    order = _order_now(client, d)
    assert order["precheck"]["nothing"] == 0 and order["precheck"]["open"] == 2
    assert d["ids"]["Shampoo Mild"] in _ok(client.get(_url(d), headers=H))["products"]
    if "entries" not in moved:  # an answer to what was shown before the change is not kept for what is there now
        r = _save(client, d, [_answer(d, "cap", "satisfied")], name="Shampoo Kids", shown=late)
        assert r.status_code == 409 and r.json()["error"]["code"] == "dry_run_outdated"


def _newer_revision() -> None:
    """A later delivery of every product's data, in no use yet."""
    with store.writing() as conn:
        cols = [c[1] for c in conn.execute("PRAGMA table_info(product_revision)")]
        row = conn.execute("SELECT * FROM product_revision LIMIT 1").fetchone()
        new = {**dict(row), "id": "newer", "normalized": '{"name": "Tube"}', "raw_hash": "newer", "rev": 99}
        conn.execute(f"INSERT INTO product_revision ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                     [new[c] for c in cols])


def test_the_dossier_shows_the_data_the_worker_will_get_not_those_the_model_was_built_from(client, drafted):
    d = drafted
    _newer_revision()
    with store.writing() as conn:
        conn.execute("UPDATE product SET current_revision_id = 'newer' WHERE id = ?", (d["ids"]["Shampoo Mild"],))
    assert _dossier(client, d)["product"] == {"name": "Tube"}


def test_a_changed_model_is_neither_read_nor_judged(client, token, drafted):
    d = drafted
    shown = _dossier(client, d)
    _ok(client.post("/api/v1/params", json={"database": "m-mild", "name": "cap_mass", "amount": 0.004}, headers=token))
    r = client.get(_url(d, d["ids"]["Shampoo Mild"]), headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "dry_run_outdated"
    _ok(client.post(f"{API}/work-orders/{d['order']}/dry-run", headers=H))
    r = _save(client, d, [_answer(d, "cap", "satisfied")], shown=shown)
    assert r.status_code == 409 and r.json()["error"]["code"] == "dry_run_outdated"


def test_a_model_too_large_to_show_in_full_settles_nothing(client, drafted, monkeypatch):
    d = drafted
    monkeypatch.setattr(knowledge_precheck, "MAX_CHARS", 100)
    out = _dossier(client, d)
    assert out["cut"] is True and out["processes"] == []
    _ok(_save(client, d, [_answer(d, "cap", "satisfied"), _answer(d, "pump", "needs_work")], cut=True))
    verdicts = _targets(_order_now(client, d))["Shampoo Mild"]["precheck"]
    assert [v["result"] for v in verdicts] == ["unclear", "needs_work"]
    assert "too large" in verdicts[0]["reason"]


def test_each_request_is_booked_once_and_goes_with_the_portfolio(client, drafted):
    d = drafted
    row = {"request_id": "gen-1", "model": "some/model", "cost_usd": 0.02, "prompt": 9000, "completion": 300}
    assert _ok(client.post(_url(d, "book"), json=row, headers=H)) == {"booked": True}
    assert _ok(client.post(_url(d, "book"), json=row, headers=H)) == {"booked": False}
    _ok(client.post(_url(d, "book"), json={"model": "some/model"}, headers=H))  # no id, no cost: still on record
    assert _order_now(client, d)["precheck"]["spent_usd"] == pytest.approx(0.02)
    _ok(_save(client, d, [_answer(d, "cap", "satisfied")]))
    _ok(client.post(f"{API}/portfolios/{d['pid']}/delete", headers=H))
    with store.reading() as conn:
        assert [conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("knowledge_precheck", "precheck_ledger")] == [0, 0]


def test_only_the_draft_of_a_knowledge_check_has_one(client, drafted):
    d = drafted
    other = _order(client, d["pid"])
    r = client.get(f"{API}/work-orders/{other['id']}/precheck", headers=H)
    assert r.status_code == 409 and _ok(client.get(f"{API}/work-orders/{other['id']}", headers=H))["precheck"] is None
    held = reservation.acquire("Recheck")
    _ok(client.post(f"{API}/work-orders/{d['order']}/start", json={"settings": {}},
                    headers={**H, "X-Prism-Reservation": held["token"]}))
    reservation.release(held["token"])
    r = client.get(_url(d), headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "work_order_started"
