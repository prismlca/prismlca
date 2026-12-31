"""Delivered values that look wrong (orchestration/product_doubts.py): a worker reports one, a person judges it, the
product data stay as delivered, and no result is put per a quantity confirmed as wrong until the list brings another."""
from __future__ import annotations

import base64
import csv
import io

import pytest
from test_orchestration_assortment import HEADER, MARKED, ROWS, _lines, _set_up, _view
from test_orchestration_confidential import _import
from test_orchestration_import import API, H
from test_orchestration_review import _end, _need, _ok, _queue, _signals, _start

from prism_lca.orchestration import product_doubts, reference_check, store

MILD = {"field": "volume", "likely": "200 ml", "reason": "The gross weight of 210 g cannot hold 250 ml."}


def _report(client, attempt, **changed):
    return client.post(f"{API}/attempts/{attempt}/doubts", json=MILD | changed, headers=H)


def _doubts(client, pid):
    return _ok(client.get(f"{API}/portfolios/{pid}/doubts", headers=H))["doubts"]


def _judge(client, pid, doubt, verdict, right_value=""):
    return client.put(f"{API}/portfolios/{pid}/doubts/{doubt}", json={"verdict": verdict, "right_value": right_value},
                      headers=H)


def _run(client, pid, ids):
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids, "title": "Autumn"}, headers=H))["run"]
    return run, _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]


def _wrong(client, pid, ids, name="Mild", **changed):
    """A doubt on a built model's product, recorded as its worker would have, and confirmed by a person."""
    with store.writing() as conn:
        attempt = conn.execute("SELECT a.id, a.task_id FROM attempt a JOIN task t ON t.id = a.task_id WHERE t.product_id = ?",
                               (ids[name],)).fetchone()
        did = product_doubts.report(conn, attempt, "V-1", *(MILD | changed).values())["id"]
    _ok(_judge(client, pid, did, "wrong", "200 ml"))
    return did


def _spread(client, pid):
    return _ok(client.get(f"{API}/portfolios/{pid}/results", headers=H))["families"][0]


def test_a_worker_reports_a_delivered_value_and_the_data_stay_as_they_are(client, project):
    pid, ids, _ = _set_up(client, build=())
    _, task = _run(client, pid, [ids["Mild"]])
    _, attempt = _start(client, task)
    first = _ok(_report(client, attempt))
    assert (first["delivered"], first["state"]) == ("0.25 l", "suspected")
    assert _ok(_report(client, attempt, likely="0.2 l"))["id"] == first["id"]  # one value, one doubt
    refused = _report(client, attempt, field="mass_net")
    assert refused.status_code == 400 and "volume" in refused.json()["error"]["message"]
    (d,) = _doubts(client, pid)
    assert (d["name"], d["column"], d["cell"], d["likely"]) == ("Mild", "Volume (ml)", "250", "0.2 l")
    assert _queue(client, pid)["counts"]["doubts"] == 1
    product = _ok(client.get(f"{API}/portfolios/{pid}/products/{ids['Mild']}", headers=H))
    assert product["fields"]["volume"] == {"value": 0.25, "unit": "l"} and product["doubts"][0]["id"] == d["id"]


def test_the_answer_judges_the_value_and_the_next_attempt_reads_it(client, project):
    pid, ids, _ = _set_up(client, build=())
    run, task = _run(client, pid, [ids["Mild"]])
    _, attempt = _start(client, task)
    need = _ok(_need(client, attempt, "Is the content 250 ml or 200 ml?"))
    did = _ok(_report(client, attempt))["id"]
    _end(client, task, attempt, "waiting")
    (group,) = _queue(client, pid)["decisions"]
    assert [d["id"] for d in group["doubts"]] == [did]
    url = f"{API}/portfolios/{pid}/decisions/{need['id']}/answer"
    # A judgement that cannot be kept leaves the question open too.
    assert client.post(url, json={"answer": "200 ml", "verdicts": [{"id": "V-none", "verdict": "wrong"}]},
                       headers=H).status_code == 404
    _ok(client.post(url, json={"answer": "200 ml", "verdicts": [{"id": did, "verdict": "wrong", "right_value": "200 ml"}]},
                    headers=H))
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "running"}, headers=H))
    task = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
    product = _ok(client.get(f"{API}/tasks/{task['id']}/briefing", headers=H))["product"]
    assert product["fields"]["volume"] == {"value": 0.25, "unit": "l"}
    assert product["doubts"] == [{"field": "volume", "delivered": "0.25 l", "likely": "200 ml", "state": "wrong",
                                  "right_value": "200 ml"}]


def test_no_result_is_put_per_a_quantity_confirmed_as_wrong(client, project):
    pid, ids, source = _set_up(client)
    assert _spread(client, pid)["per_l"]["n"] == 3
    did = _wrong(client, pid, ids)
    family = _spread(client, pid)
    assert (family["per_l"]["n"], family["per_piece"]["n"], family["doubtful"]) == (2, 3, 1)
    item = next(i for g in _queue(client, pid)["groups"].values() for i in g if i["name"] == "Mild")
    assert item["per_quantity"] is None and "the delivered volume, 0.25 l, is confirmed wrong" in item["quantity_doubt"]
    # Not a product without a size, and not outdated: the model itself is as good as it was.
    assert item["state"] == "needs_review" and "mass" not in [r["signal"] for r in item["reasons"]]
    # The footprint of a pack holds; per litre sold it is left out.
    mild = _lines(pid)["Mild"]
    assert mild["footprint"] == pytest.approx(500) and mild["quantity"] is None and "confirmed wrong" in mild["quantity_doubt"]
    assert _view(client, pid)["whole"]["per_quantity"][0]["products"] == 2
    out = _ok(client.get(f"{API}/portfolios/{pid}/results/export", params={"format": "csv"}, headers=H))
    row = next(r for r in csv.DictReader(io.StringIO(base64.b64decode(out["base64"]).decode("utf-8-sig")))
               if r["product_name"] == "Mild")
    assert row["value"] == "0.5" and row["value_per_quantity"] == "" and "confirmed wrong" in row["note"]
    # Taken back, or right as delivered: every figure is there again.
    _ok(_judge(client, pid, did, "right"))
    assert _spread(client, pid)["per_l"]["n"] == 3


def test_a_delivery_with_another_value_settles_it_and_the_same_one_does_not(client, project):
    pid, ids, source = _set_up(client)
    _wrong(client, pid, ids)
    _import(client, pid, [[*ROWS[0][:5], 1001], *ROWS[1:]], source, MARKED, HEADER)
    assert [d["state"] for d in _doubts(client, pid)] == ["wrong"]
    _import(client, pid, [[*ROWS[0][:2], 200, *ROWS[0][3:]], *ROWS[1:]], source, MARKED, HEADER)
    assert _doubts(client, pid) == []
    # The model is still the one built from the wrong value, so its result is not put per litre before it is updated.
    assert _spread(client, pid)["per_l"]["n"] == 2
    _import(client, pid, ROWS, source, MARKED, HEADER)
    assert [d["state"] for d in _doubts(client, pid)] == ["wrong"]


def test_a_model_per_litre_needs_no_delivered_volume_but_its_pack_does(client, project):
    pid, ids, _ = _set_up(client, signals=lambda n: _signals(0.5, unit="l"))
    _wrong(client, pid, ids)
    assert _spread(client, pid)["per_l"]["n"] == 3
    mild = _lines(pid)["Mild"]
    assert mild["reason"] == "doubtful" and "is confirmed wrong" in mild["why"] and mild["footprint"] is None


def test_a_model_of_one_wash_load_is_not_taken_for_the_pack_when_the_count_is_wrong():
    counted = {"count": {"value": 20, "unit": "Wl"}}
    load = {"amount": 1, "unit": "Wl"}
    assert reference_check.per_piece(0.1, load, counted, counted)[0] == pytest.approx(2.0)
    assert reference_check.per_piece(0.1, load, {}, counted)[0] is None
    assert reference_check.per_piece(2.0, {"amount": 1, "unit": "unit"}, {}, counted)[0] == 2.0


def test_no_text_quoting_a_column_made_private_stays_with_a_doubt(client, project):
    rows = [[*r, "Secret blend"] for r in ROWS]
    pid, ids, source = _set_up(client, header=[*HEADER, "Recipe"], rows=rows)
    _wrong(client, pid, ids)
    with store.writing() as conn:
        attempt = conn.execute("SELECT a.id, a.task_id FROM attempt a JOIN task t ON t.id = a.task_id WHERE t.product_id = ?",
                               (ids["Mild"],)).fetchone()
        product_doubts.report(conn, attempt, "V-2", "name", "Secret blend mild", "As the recipe says.")
    _import(client, pid, rows, source, MARKED | {"Recipe": {"field": "private"}}, [*HEADER, "Recipe"])
    # The plain quantity and its judgement stay, without the reason; the one in free words goes.
    assert [(d["field"], d["state"], d["right_value"], d["reason"]) for d in _doubts(client, pid)] == [
        ("volume", "wrong", "200 ml", "")]


def test_a_judgement_the_model_does_not_know_is_marked(client, project):
    pid, ids, _ = _set_up(client)
    did = _wrong(client, pid, ids)

    def marked():
        item = next(i for g in _queue(client, pid)["groups"].values() for i in g if i["name"] == "Mild")
        return item["doubts"][0]["after_build"]

    assert marked() is False  # 200 ml is what the worker took
    _ok(_judge(client, pid, did, "wrong", "0.2 l"))
    assert marked() is False  # the same amount
    _ok(_judge(client, pid, did, "wrong", "220 ml"))
    assert marked() is True
    _ok(_judge(client, pid, did, "right"))
    assert marked() is True
    with store.writing() as conn:  # built again since: that attempt was briefed with the judgement
        conn.execute("UPDATE attempt SET started_at = '9999' WHERE id = (SELECT attempt_id FROM binding WHERE product_id = ?)",
                     (ids["Mild"],))
    assert marked() is False


def test_the_file_for_the_product_data_says_what_to_correct(client, project):
    pid, ids, _ = _set_up(client)
    _wrong(client, pid, ids)
    with store.writing() as conn:
        attempt = conn.execute("SELECT a.id, a.task_id FROM attempt a JOIN task t ON t.id = a.task_id WHERE t.product_id = ?",
                               (ids["Kids"],)).fetchone()
        product_doubts.report(conn, attempt, "V-2", "name", "Kids' shampoo", "=Too short")
    out = _ok(client.get(f"{API}/portfolios/{pid}/doubts/export", params={"format": "csv"}, headers=H))
    rows = list(csv.DictReader(io.StringIO(base64.b64decode(out["base64"]).decode("utf-8-sig"))))
    assert [(r["product_key"], r["column"], r["delivered"], r["right_value"], r["status"]) for r in rows] == [
        ("A-2", "Name", "Kids", "Kids' shampoo", "not judged yet"),
        ("A-1", "Volume (ml)", "250", "200 ml", "confirmed wrong")]
    assert _ok(client.get(f"{API}/portfolios/{pid}/doubts/export", headers=H))["filename"].endswith(".xlsx")
    assert _judge(client, pid, "V-none", "wrong").status_code == 404


def test_doubts_go_with_a_column_made_private_and_with_the_portfolio(client, project):
    pid, ids, source = _set_up(client, header=[*HEADER, "Pump"], rows=[[*r, "PP"] for r in ROWS])
    _wrong(client, pid, ids, field="Pump", likely="PE")
    assert _doubts(client, pid)[0]["field"] == "extra.Pump"
    _import(client, pid, [[*r, "PP"] for r in ROWS], source, MARKED | {"Pump": {"field": "private"}}, [*HEADER, "Pump"])
    with store.reading() as conn:
        assert conn.execute("SELECT COUNT(*) FROM product_doubt").fetchone()[0] == 0
    _wrong(client, pid, ids)
    _ok(client.post(f"{API}/portfolios/{pid}/delete", headers=H))
    with store.reading() as conn:
        assert conn.execute("SELECT COUNT(*) FROM product_doubt").fetchone()[0] == 0
