"""The footprint of everything a portfolio sells (orchestration/assortment.py): units sold times the result per piece,
only where both are certain, by the tree; and that nothing but its own route and export reads it."""
from __future__ import annotations

import base64
import csv
import io
import json
import re
from pathlib import Path

import pytest
from openpyxl import load_workbook
from test_orchestration_confidential import _import, _ok
from test_orchestration_import import API, H, portfolio, products
from test_orchestration_review import WATER, _build_all, _signals

from prism_lca.orchestration import assortment, reference_check, store

HEADER = ["Article no", "Name", "Volume (ml)", "Category", "Revenue (EUR)", "Units sold"]
ROWS = [
    ["A-1", "Mild", 250, "Hair care", 4000, 1000],
    ["A-2", "Kids", 500, "Hair care", 1000, 200],
    ["A-3", "Soap", 100, "Hands", 500, 100],
    ["A-4", "Balm", 100, "Hands", 500, 300],
]
MARKED = {"Revenue (EUR)": {"field": "sales_revenue"}, "Units sold": {"field": "units_sold"},
          "Category": {"field": "category"}}


def _set_up(client, rows=ROWS, header=HEADER, marked=MARKED, build=("Mild", "Kids", "Soap"), signals=lambda n: _signals(0.5),
            **profile):
    pid = portfolio(client)
    _, done = _import(client, pid, rows, marked=marked, header=header)
    ids = {p["name"]: p["id"] for p in products(client, pid)}
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    body = {"background": {"database": ""}, "pilots_per_family": 0, **profile}
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": dict(cur["body"], **body)}, headers=H))
    if build:
        _ok(client.post(f"{API}/portfolios/{pid}/classify/decide", json={
            "product_ids": list(ids.values()), "family": "Care", "state": "confirmed"}, headers=H))
        _build_all(client, pid, [ids[n] for n in build], signals)
    return pid, ids, done["source_id"]


def _view(client, pid, **query):
    return _ok(client.get(f"{API}/portfolios/{pid}/assortment", params=query, headers=H))


def _lines(pid):
    with store.reading() as conn:
        return {x["name"]: x for x in assortment.read(conn, pid).lines}


def test_the_sum_is_units_times_result_with_what_it_covers(client, project):
    pid, _, _ = _set_up(client)
    v = _view(client, pid)
    w = v["whole"]
    assert (v["unit"], w["footprint"]) == ("kg CO2-Eq", pytest.approx(650))
    assert (w["counted"], w["products"], w["pieces_counted"], w["pieces"]) == (3, 4, 1300, 1600)
    assert w["reasons"] == {"no_result": 1} and w["states"] == {"needs review": pytest.approx(650)}
    # The ratios divide the contributions by the revenue and the litres of the same three products.
    assert w["per_money"] == [{"unit": "EUR", "value": pytest.approx(650 / 5500), "products": 3}]
    assert w["per_quantity"] == [{"unit": "l", "value": pytest.approx(650 / 360), "products": 3}]
    assert v["deliveries"][0]["units"]["column"] == "Units sold" and v["deliveries"][0]["units"]["file"] == "list.xlsx"
    assert _view(client, pid, method=json.dumps(WATER))["whole"]["footprint"] == pytest.approx(6500)
    assert client.get(f"{API}/portfolios/{pid}/assortment", params={"method": "x"}, headers=H).status_code == 404


def test_the_tree_is_browsed_down_to_each_product_once(client, project):
    pid, ids, _ = _set_up(client)
    top = _view(client, pid)
    assert [n["name"] for n in top["nodes"]] == ["Hair care", "Hands"] and top["rows"] == []
    assert [n["share"] for n in top["nodes"]] == [pytest.approx(600 / 650), pytest.approx(50 / 650)]
    hair = _view(client, pid, node=top["nodes"][0]["id"])
    assert [p["name"] for p in hair["path"]] == ["Hair care"]
    family = _view(client, pid, node=hair["nodes"][0]["id"])
    assert [r["name"] for r in family["rows"]] == ["Mild", "Kids"] and hair["rows"] == []
    assert family["here"]["footprint"] == pytest.approx(600) and family["whole"]["footprint"] == pytest.approx(650)
    page = _view(client, pid, node=hair["nodes"][0]["id"], offset=1, limit=1)
    assert ([r["name"] for r in page["rows"]], page["total"]) == (["Kids"], 2)
    # A product directly in a category stands beside its sub-nodes, and is in the category's sum once.
    with store.writing() as conn:
        conn.execute("UPDATE product SET node_id = ? WHERE id = ?", (top["nodes"][0]["id"], ids["Soap"]))
        conn.execute("UPDATE product SET node_id = NULL WHERE id = ?", (ids["Balm"],))
    hair = _view(client, pid, node=top["nodes"][0]["id"])
    assert hair["here"]["footprint"] == pytest.approx(650) and [r["name"] for r in hair["rows"]] == ["Soap"]
    last = _view(client, pid)["nodes"][-1]
    assert last["id"] == "none" and last["footprint"] is None
    assert [r["name"] for r in _view(client, pid, node="none")["rows"]] == ["Balm"]


def test_only_the_last_delivery_with_units_counts(client, project):
    pid, _, source = _set_up(client, build=())
    # Mild twice, so both rows are refused and its old figure stays; Balm is gone from the list; Soap has no figure.
    rows = [[*ROWS[0][:5], 1], [*ROWS[0][:5], 2], ROWS[1], [*ROWS[2][:5], None]]
    _import(client, pid, rows, source, MARKED, HEADER)
    lines = _lines(pid)
    assert {n: x["reason"] for n, x in lines.items()} == {"Mild": "old_sales", "Kids": "no_result", "Soap": "no_sales"}
    v = _view(client, pid)
    assert v["delisted"] == 1 and v["deliveries"][0]["unread"] == 2 and v["whole"]["footprint"] is None
    assert v["whole"]["share"] is None and v["whole"]["pieces"] == 200


def test_a_later_delivery_without_the_column_keeps_the_figures(client, project):
    pid, _, source = _set_up(client)
    _import(client, pid, [r[:4] for r in ROWS], source, {"Category": {"field": "category"}}, HEADER[:4])
    assert _view(client, pid)["whole"]["footprint"] == pytest.approx(650)


def test_figures_imported_before_the_columns_were_recorded_count(client, project):
    pid, _, _ = _set_up(client)
    with store.writing() as conn:
        for r in conn.execute("SELECT id, stats FROM source_snapshot").fetchall():
            stats = {k: v for k, v in json.loads(r["stats"]).items() if k != "sales_columns"}
            conn.execute("UPDATE source_snapshot SET stats = ? WHERE id = ?", (json.dumps(stats), r["id"]))
    v = _view(client, pid)
    assert v["whole"]["footprint"] == pytest.approx(650) and v["deliveries"][0]["units"]["column"] == "Units sold"


def test_revenue_of_another_delivery_is_not_put_beside_the_units(client, project):
    pid, _, source = _set_up(client)
    rows, header = [[*r[:4], r[5]] for r in ROWS], [*HEADER[:4], "Units sold"]
    _import(client, pid, rows, source, {k: MARKED[k] for k in ("Category", "Units sold")}, header)
    w = _view(client, pid)["whole"]
    assert w["footprint"] == pytest.approx(650) and w["per_money"] == []


def test_a_pack_that_changed_its_size_and_another_boundary_do_not_count(client, project):
    pid, _, source = _set_up(client)
    _import(client, pid, [[*ROWS[0][:2], 300, *ROWS[0][3:]], *ROWS[1:]], source, MARKED, HEADER)
    assert _lines(pid)["Mild"]["reason"] == "size_changed" and _lines(pid)["Kids"]["footprint"] == pytest.approx(100)
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()["body"]
    other = "cradle-to-gate" if cur["boundary"] != "cradle-to-gate" else "cradle-to-grave"
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": dict(cur, boundary=other), "confirm": True}, headers=H))
    assert _lines(pid)["Kids"]["reason"] == "boundary"


def _one(units, unit=None, column="Units sold", reference=("unit", 1), score=2.0, now=None, revenue=None):
    now = {"kg": 0.5} if now is None else now
    e = {"product_id": "p", "key": "k", "name": "n", "family": None, "kind": "published", "state": "accepted",
         "values": {"m": {"score": score, "unit": "kg CO2-Eq", "origin": "accepted"}}, "quantities": now, "delivered_quantities": now,
         "signals": {"reference": {"unit": reference[0], "amount": reference[1]}}}
    d = {"snapshot": "s", "file": "f", "column": column, "at": ""}
    figures = {"units": {"value": units, "unit": unit, "snapshot": "s"}} | (
        {"revenue": {"value": revenue[0], "unit": revenue[1], "snapshot": "s"}} if revenue else {})
    return assortment._line(e, {"node_id": None, "quantities": now, "delivered": now, "withheld": None}, figures, {"units": d, "revenue": d}, "m",
                            "kg CO2-Eq", "", {})


@pytest.mark.parametrize(("case", "footprint"), [
    ({"units": 10}, 20), ({"units": 10, "unit": "Stück"}, 20), ({"units": 10, "unit": "Stk."}, 20),
    ({"units": -5}, 0),                                                     # more returned than sold
    ({"units": 10, "unit": "Tsd"}, None),                                   # thousands are not read as pieces
    ({"units": 10, "unit": "kg"}, 40), ({"units": 10000, "column": "Sold (g)"}, 40),
    ({"units": 10, "column": "Units sold (Q1 2025)"}, 20), ({"units": 10, "column": "Units sold (FY25) [Stk]"}, 20),
    ({"units": 10, "column": "Units sold (Tsd)"}, None), ({"units": 10, "column": "Units sold (in 1000)"}, None),
    # Ten 1 kg packs of 20 wash loads, sold by the kg.
    ({"units": 10, "unit": "kg", "score": 0.1, "reference": ("Wl", 1),
      "now": {"kg": 1.0, "count": {"value": 20, "unit": "Wl"}}}, 20),
    ({"units": 10, "unit": "kg", "reference": ("Wl", 1)}, None), ({"units": 10, "unit": "kg", "reference": ("g", 500)}, 40),
    ({"units": 10, "unit": "l"}, None),                                     # nothing says how many litres it holds
    ({"units": 10, "reference": ("kg", 1)}, 10), ({"units": 10, "reference": ("kg", 1), "now": {"l": 1.0}}, None),
    ({"units": 10, "reference": ("Wl", 1), "now": {"kg": 1.0, "count": {"value": 20, "unit": "WL"}}}, 400),
    ({"units": 10, "reference": ("Wl", 1)}, None),                          # nor how many wash loads
    ({"units": 10, "reference": ("piece", 4)}, 5), ({"units": 10, "reference": ("unit", None)}, None),
    ({"units": 10, "reference": ("piece", 1), "now": {"count": {"value": 20, "unit": "piece"}}}, 20),
])
def test_only_a_certain_conversion_counts(case, footprint):
    line = _one(**case)
    assert line["footprint"] == (None if footprint is None else pytest.approx(footprint))
    assert bool(line["why"]) == (footprint is None)


def test_what_a_contribution_is_put_per():
    assert _one(10)["quantity"] == {"value": 5.0, "unit": "kg"}
    assert _one(10, "kg")["quantity"] == {"value": 10.0, "unit": "kg"}
    assert _one(10, now={"count": {"value": 3, "unit": "Wl"}})["quantity"] is None
    assert _one(10, revenue=(5, "€"))["money"] == {"value": 5, "unit": "EUR"}
    assert _one(10, revenue=(5, None))["money"] is None and _one(10, revenue=(0, "EUR"))["money"] is None


def test_credits_stay_negative_and_a_total_not_above_zero_has_no_shares():
    lines = [_one(10, score=-3.0), _one(10, score=1.0)]
    assert assortment.summed(lines)["footprint"] == -20 and assortment.summed(lines)["share"] is None
    assert assortment.summed(lines[1:], 40.0)["share"] == 0.25
    assert assortment.summed([])["footprint"] is None


def test_a_model_of_one_wash_load_is_put_per_pack_beside_a_supplier_value_too():
    assert reference_check.per_piece(0.1, {"amount": 1, "unit": "Wl"}, {"count": {"value": 20, "unit": "WL"}})[0] == \
        pytest.approx(2.0)


def test_the_export_lets_every_contribution_be_worked_out_again(client, project):
    pid, _, _ = _set_up(client)
    url = f"{API}/portfolios/{pid}/assortment/export"
    out = _ok(client.get(url, params={"format": "csv"}, headers=H))
    rows = list(csv.DictReader(io.StringIO(base64.b64decode(out["base64"]).decode("utf-8-sig"))))
    assert len(rows) == out["rows"] == 4
    for r in rows:
        if r["footprint"]:
            assert float(r["units_sold"]) * float(r["value_per_unit_sold"]) == pytest.approx(float(r["footprint"]))
            assert float(r["footprint"]) / float(r["revenue"]) == pytest.approx(float(r["footprint_per_currency_unit"]))
        else:
            assert r["product_name"] == "Balm" and r["note"] and r["units_sold"]
    wb = load_workbook(io.BytesIO(base64.b64decode(_ok(client.get(url, headers=H))["base64"])))
    assert wb.sheetnames == ["Products", "Sums", "About"]
    sums = [[c.value for c in r] for r in wb["Sums"].iter_rows(min_row=2)]
    assert sums[0][:3] == [0, "Whole portfolio", pytest.approx(650)]
    assert sum(r[2] for r in sums if r[0] == 1) == pytest.approx(650)
    results = _ok(client.get(f"{API}/portfolios/{pid}/results/export", params={"format": "csv"}, headers=H))
    assert "units_sold" not in base64.b64decode(results["base64"]).decode("utf-8-sig")


def test_nothing_but_its_route_and_export_reads_the_footprint():
    """A contribution divided by the result per piece is the units sold, which no language model may see."""
    src = Path(assortment.__file__).parents[1]
    readers = {p.name for p in src.rglob("*.py") if re.search(
        r"^\s*(?:from .*import .*\bassortment\w*\b|import .*\bassortment|assortment\w*,$)|orchestration\.assortment",
        p.read_text(encoding="utf-8"), re.M)}
    assert readers == {"assortment_routes.py", "assortment_chart.py", "assortment_export.py", "router.py"}, (
        "The assortment's footprint gives sales figures away. It may be shown to a person and nothing else: no "
        "briefing, no filter and no tool's answer may read it.")
