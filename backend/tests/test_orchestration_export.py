"""The results of a portfolio as files (orchestration/results_export.py) and as the pages of the Results tab
(orchestration/results.py).

The column lists below are spelled out on purpose, not read from the module: they are the contract scripts rely
on. A new column is appended to its list here and in the module, and CONTRACT_VERSION goes up by one in both;
renaming, removing or reordering a column is a breaking change and is not done.
"""
from __future__ import annotations

import base64
import csv
import io

import pytest
from openpyxl import load_workbook
from test_orchestration_import import API, H
from test_orchestration_review import (
    GWP,
    SHAMPOOS,
    WATER,
    _binding,
    _build_all,
    _ok,
    _setup,
    _signals,
)

from prism_lca.engine import reservation
from prism_lca.errors import PrismError
from prism_lca.orchestration import results, results_export, store

CONTRACT_VERSION = 4
LONG = [
    "contract_version", "product_id", "product_key", "product_name", "family", "status", "model",
    "model_fingerprint", "product_revision_id", "profile_revision", "background", "reference_amount",
    "reference_unit", "reference_name", "indicator_key", "indicator", "value", "unit", "value_per_quantity",
    "quantity_basis", "value_origin", "accepted_at", "accepted_by", "run_id", "task_id", "review_light",
    "review_priority", "worker_score", "note", "after_build", "supplier_value", "supplier_unit", "supplier_per",
    "supplier_indicator_key", "supplier_boundary", "supplier_tolerance", "supplier_source", "worker_concerns",
]
WIDE = [
    "contract_version", "product_id", "product_key", "product_name", "family", "status", "model",
    "model_fingerprint", "product_revision_id", "profile_revision", "background", "reference_amount",
    "reference_unit", "reference_name", "value_origin", "accepted_at", "accepted_by", "run_id", "task_id",
    "review_light", "review_priority", "worker_score", "note", "after_build", "supplier_value", "supplier_unit",
    "supplier_per", "supplier_indicator_key", "supplier_boundary", "supplier_tolerance", "supplier_source",
    "worker_concerns",
]


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _export(client, pid, fmt="csv", layout="long"):
    out = _ok(client.get(f"{API}/portfolios/{pid}/results/export", params={"format": fmt, "layout": layout},
                         headers=H))
    return out, base64.b64decode(out["base64"])


def _csv(data: bytes) -> list[dict]:
    return list(csv.DictReader(io.StringIO(data.decode("utf-8"))))


def _portfolio(client):
    """Shampoo 1 accepted, Shampoo 2 waiting for review, Shampoo 3 stale, the hand soap without a model."""
    pid, by_name = _setup(client, SHAMPOOS[:3] + [["H-1", "Hand soap", "K", "Skin care", 300]])
    built = _build_all(client, pid, [by_name[f"Shampoo {i}"] for i in (1, 2, 3)], lambda n: _signals(0.25))
    _ok(client.post(f"{API}/portfolios/{pid}/accept",
                    json={"binding_ids": [_binding(client, built["Shampoo 1"]["task"]["id"])["id"]]}, headers=H))
    stale = _binding(client, built["Shampoo 3"]["task"]["id"])["id"]
    with store.writing() as conn:  # outdated by something that changed meanwhile
        conn.execute("UPDATE binding SET state = 'stale', stale_reason = 'Changed meanwhile: profile.' WHERE id = ?",
                     (stale,))
    return pid, by_name, built


def test_the_contract_columns_and_version_are_the_ones_scripts_rely_on():
    assert results_export.CONTRACT_VERSION == CONTRACT_VERSION
    assert results_export.LONG_COLUMNS == LONG
    assert results_export.WIDE_COLUMNS == WIDE
    assert set(LONG) | set(WIDE) <= set(results_export.MEANING)


def test_the_long_layout_has_a_row_per_product_and_indicator_with_status_and_provenance(client, project):
    pid, by_name, built = _portfolio(client)
    out, data = _export(client, pid)
    assert out["contract_version"] == CONTRACT_VERSION and out["layout"] == "long" and out["rows"] == 8
    assert out["filename"].endswith(".csv") and "results long" in out["filename"]
    lines = list(csv.reader(io.StringIO(data.decode("utf-8"))))
    assert lines[0] == LONG
    rows = _csv(data)
    assert {r["contract_version"] for r in rows} == {str(CONTRACT_VERSION)}
    # Every product with every indicator: a pivot or a join finds each one.
    assert [(r["product_name"], r["indicator"]) for r in rows] == [
        (p, i) for p in ("Hand soap", "Shampoo 1", "Shampoo 2", "Shampoo 3")
        for i in ("IPCC 2021 › climate change › GWP 100a", "AWARE › water use")]
    by = {(r["product_name"], r["indicator_key"]): r for r in rows}
    gwp = '["IPCC 2021", "climate change", "GWP 100a"]'
    assert {name: by[(name, gwp)]["status"] for name in ("Shampoo 1", "Shampoo 2", "Shampoo 3", "Hand soap")} == {
        "Shampoo 1": "accepted", "Shampoo 2": "needs_review", "Shampoo 3": "stale", "Hand soap": "not_built"}

    accepted = by[("Shampoo 1", gwp)]
    task = built["Shampoo 1"]["task"]
    assert accepted["value"] == "0.25" and accepted["unit"] == "kg CO2-Eq" and accepted["value_origin"] == "accepted"
    assert accepted["accepted_by"] == "you" and accepted["accepted_at"]
    assert accepted["value_per_quantity"] == "1.0" and accepted["quantity_basis"] == "l"
    assert accepted["product_id"] == by_name["Shampoo 1"] and accepted["product_key"] == "S-1"
    assert accepted["model"] == built["Shampoo 1"]["database"] and accepted["task_id"] == task["id"]
    assert accepted["run_id"] == task["run_id"] and accepted["profile_revision"]
    assert accepted["model_fingerprint"] == _binding(client, task["id"])["fingerprint"]
    assert accepted["product_revision_id"] and accepted["reference_amount"] == "1.0" and accepted["reference_name"]
    waiting = by[("Shampoo 2", gwp)]
    assert waiting["value_origin"] == "published" and waiting["accepted_at"] == "" and waiting["value"] == "0.25"
    soap = by[("Hand soap", gwp)]
    assert soap["value"] == "" and soap["model"] == "" and "no model built yet" in soap["note"]


def test_the_wide_layout_has_a_row_per_product_and_a_column_per_indicator(client, project):
    pid, by_name, _ = _portfolio(client)
    out, data = _export(client, pid, layout="wide")
    lines = list(csv.reader(io.StringIO(data.decode("utf-8"))))
    assert lines[0] == WIDE + ["IPCC 2021 › climate change › GWP 100a [kg CO2-Eq]", "AWARE › water use [m3]"]
    rows = {r["product_name"]: r for r in _csv(data)}
    assert out["rows"] == len(rows) == 4 and {r["contract_version"] for r in rows.values()} == {str(CONTRACT_VERSION)}
    assert rows["Shampoo 1"]["IPCC 2021 › climate change › GWP 100a [kg CO2-Eq]"] == "0.25"
    assert rows["Shampoo 1"]["AWARE › water use [m3]"] == "2.5" and rows["Shampoo 1"]["status"] == "accepted"
    assert rows["Hand soap"]["AWARE › water use [m3]"] == "" and "no model built yet" in rows["Hand soap"]["note"]


def test_an_indicator_in_two_units_is_refused_in_the_wide_layout_and_keeps_its_units_in_the_long(client, project):
    pid, _, built = _portfolio(client)
    with store.writing() as conn:  # the method was changed between two publications
        conn.execute("UPDATE idx_result SET unit = 'g CO2-Eq' WHERE model = ? AND unit = 'kg CO2-Eq'",
                     (built["Shampoo 2"]["database"],))
    for fmt in ("csv", "xlsx"):
        r = client.get(f"{API}/portfolios/{pid}/results/export", params={"format": fmt, "layout": "wide"}, headers=H)
        assert r.status_code == 409 and r.json()["error"]["code"] == "export_mixed_units", r.text
        assert "kg CO2-Eq, g CO2-Eq" in r.json()["error"]["message"] and "long" in r.json()["error"]["hint"]
    rows = [r for r in _csv(_export(client, pid)[1]) if r["indicator"].startswith("IPCC")]
    units = {r["product_name"]: r["unit"] for r in rows if r["value"]}
    assert units["Shampoo 1"] == "kg CO2-Eq" and units["Shampoo 2"] == "g CO2-Eq"


@pytest.mark.parametrize("layout", ["long", "wide"])
def test_the_xlsx_carries_the_same_columns_and_names_its_contract(client, project, layout):
    pid, _, _ = _portfolio(client)
    out, data = _export(client, pid, "xlsx", layout)
    wb = load_workbook(io.BytesIO(data))
    assert wb.sheetnames == ["Results", "Contract", "Columns"] and out["mime"].endswith("spreadsheetml.sheet")
    sheet = list(wb["Results"].iter_rows(values_only=True))
    assert list(sheet[0][:len(WIDE if layout == "wide" else LONG)]) == (WIDE if layout == "wide" else LONG)
    assert {r[0] for r in sheet[1:]} == {CONTRACT_VERSION} and len(sheet) - 1 == out["rows"]
    about = dict(wb["Contract"].iter_rows(values_only=True))
    assert about["contract_version"] == CONTRACT_VERSION and about["layout"] == layout and about["portfolio"]
    assert about["rows"] == out["rows"] and about["exported_at"]
    columns = {r[0]: r[1:] for r in wb["Columns"].iter_rows(min_row=2, values_only=True)}
    assert list(columns) == list(sheet[0]) and all(meaning for meaning, _ in columns.values())
    if layout == "wide":
        assert columns["AWARE › water use [m3]"][1] == '["AWARE", "water use"]'


def test_an_xlsx_past_a_sheets_rows_is_refused_with_the_way_out(client, project, monkeypatch):
    pid, _, _ = _portfolio(client)
    monkeypatch.setattr(results_export, "MAX_ROWS", 8)  # 8 long rows and a header: one row too many
    r = client.get(f"{API}/portfolios/{pid}/results/export", params={"format": "xlsx"}, headers=H)
    assert r.status_code == 413 and r.json()["error"]["code"] == "export_too_large"
    assert "CSV" in r.json()["error"]["hint"] and "wide" in r.json()["error"]["hint"]
    assert _export(client, pid, "xlsx", "wide")[0]["rows"] == 4  # one row per product still fits
    assert _export(client, pid, "csv")[0]["rows"] == 8  # CSV has no row limit

    monkeypatch.undo()
    results_export.check_sheet(LONG, 1_048_575, "long")  # with the header exactly a full sheet
    with pytest.raises(PrismError) as err:
        results_export.check_sheet(LONG, 1_048_576, "long")
    assert "1,048,576 rows" in err.value.message and err.value.status_code == 413


def test_text_in_an_xlsx_stays_text():
    row = ["=1+1" if c == "product_name" else "#N/A" if c == "family" else None for c in LONG]
    data = results_export.to_xlsx("long", LONG, [row], {"methods": []}, "P", "2026-01-03T18:00:00+00:00")
    cells = list(load_workbook(io.BytesIO(data))["Results"].iter_rows(min_row=2))[0]
    assert cells[LONG.index("product_name")].value == "=1+1" and cells[LONG.index("product_name")].data_type == "s"
    assert cells[LONG.index("family")].value == "#N/A" and cells[LONG.index("family")].data_type == "s"


# -- the pages of the Results tab -----------------------------------------------------------------------------
def test_the_results_table_pages_and_filters_but_keeps_the_whole_portfolio_in_view(client, project):
    pid, _, _ = _portfolio(client)
    url = f"{API}/portfolios/{pid}/results"
    first = _ok(client.get(url, params={"limit": 2}, headers=H))
    assert first["total"] == first["products"] == 4 and first["offset"] == 0 and first["limit"] == 2
    assert [r["name"] for r in first["rows"]] == ["Hand soap", "Shampoo 1"]  # by family, then name
    second = _ok(client.get(url, params={"limit": 2, "offset": 2}, headers=H))
    assert [r["name"] for r in second["rows"]] == ["Shampoo 2", "Shampoo 3"]
    assert first["methods"] == second["methods"] == [GWP, WATER] and first["families"] == second["families"]

    found = _ok(client.get(url, params={"q": "shampoo 2"}, headers=H))
    assert [r["name"] for r in found["rows"]] == ["Shampoo 2"] and found["total"] == 1 and found["products"] == 4
    assert found["families"] == first["families"]  # the spread stays the whole portfolio's
    assert _ok(client.get(url, params={"q": "S-3"}, headers=H))["total"] == 1  # the key
    assert _ok(client.get(url, params={"q": "100%"}, headers=H))["total"] == 0  # wildcards taken literally
    family = _ok(client.get(url, params={"family": "Shampoo"}, headers=H))
    assert family["total"] == 3 and {r["family"] for r in family["rows"]} == {"Shampoo"}
    assert _ok(client.get(url, params={"family": "Hand soap", "q": "hand"}, headers=H))["total"] == 1
    assert client.get(url, params={"limit": 201}, headers=H).status_code == 422


def test_a_supplier_value_is_exported_on_the_row_of_its_indicator(client, project):
    pid, by_name, _built = _portfolio(client)
    _ok(client.put(f"{API}/products/{by_name['Shampoo 2']}/supplier-value",
                   json={"method": GWP, "value": 0.3, "unit": "kg CO2-Eq", "source": "Supplier PCF"}, headers=H))
    rows = [r for r in _csv(_export(client, pid)[1]) if r["product_name"] == "Shampoo 2"]
    by_indicator = {r["indicator"]: r for r in rows}
    gwp = by_indicator[" › ".join(GWP)]
    assert gwp["supplier_value"] == "0.3" and gwp["supplier_per"] == "piece" and gwp["supplier_tolerance"] == "1.5"
    assert gwp["supplier_source"] == "Supplier PCF" and gwp["supplier_indicator_key"].startswith('["IPCC 2021"')
    assert by_indicator[" › ".join(WATER)]["supplier_value"] == ""
    wide = [r for r in _csv(_export(client, pid, layout="wide")[1]) if r["product_name"] == "Shampoo 2"]
    assert wide[0]["supplier_value"] == "0.3"


def test_a_supplier_value_under_an_indicator_no_longer_ticked_keeps_a_row_in_the_long_layout(client, project):
    pid, by_name, _built = _portfolio(client)
    for name in ("Shampoo 2", "Hand soap"):
        _ok(client.put(f"{API}/products/{by_name[name]}/supplier-value",
                       json={"method": GWP, "value": 0.3, "unit": "kg CO2-Eq", "source": "Supplier PCF"}, headers=H))
    with store.reading() as conn:
        g = results.gather(conn, pid)
    gwp = next(k for k in g["methods"] if k.startswith('["IPCC 2021"'))
    g["methods"] = [k for k in g["methods"] if k != gwp]  # the profile ticks only the water indicator now
    rows = [dict(zip(results_export.LONG_COLUMNS, r, strict=True)) for r in results_export.long_rows(g)]
    shampoo = [r for r in rows if r["product_name"] == "Shampoo 2"]
    filed = next(r for r in shampoo if r["indicator_key"] == gwp)
    assert filed["supplier_value"] == 0.3 and filed["value"] == 0.25  # the model's own result in it stays beside
    assert [r["indicator_key"] for r in shampoo if r["supplier_value"] is not None] == [gwp]
    soap = next(r for r in rows if r["product_name"] == "Hand soap" and r["indicator_key"] == gwp)
    assert soap["supplier_value"] == 0.3 and soap["value"] is None and "does not tick" in soap["note"]
    # A product without a supplier value gets no row for it.
    assert gwp not in {r["indicator_key"] for r in rows if r["product_name"] == "Shampoo 1"}
