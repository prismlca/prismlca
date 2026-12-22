"""The pre-check before a knowledge re-check (orchestration/knowledge_precheck.py): what a target's dossier holds, that a
verdict counts only for the state it was given for, that it is advice — nothing is left out because of it —, and that
each provider request is on record once."""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H
from test_orchestration_knowledge import _ok
from test_orchestration_knowledge_recheck import _entry, _published
from test_orchestration_work_orders import _order, _targets
from test_orchestration_work_orders import _setup as _order_setup

from prism_lca.engine import reservation
from prism_lca.orchestration import knowledge_precheck, store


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
    assert before["precheck"] == {"nothing": 0, "work": 0, "open": 2, "spent_usd": 0}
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
    assert order["precheck"] == {"nothing": 1, "work": 1, "open": 0, "spent_usd": 0}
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
