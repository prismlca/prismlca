"""What the charts of the Assortment and the Results tab draw (orchestration/assortment_chart.py, results_chart.py): the
same figures as the tables beside them, in one answer."""
from __future__ import annotations

import json

import pytest
from test_orchestration_assortment import _set_up, _view
from test_orchestration_confidential import _ok
from test_orchestration_import import API, H
from test_orchestration_review import WATER


def _chart(client, pid, what="assortment", **query):
    return _ok(client.get(f"{API}/portfolios/{pid}/{what}/chart", params=query, headers=H))


def _leaves(items):
    return [x for i in items for x in (_leaves(i["children"]) if "children" in i else [i])]


def test_the_tree_holds_every_product_of_the_sum_once(client, project):
    pid, _, _ = _set_up(client)
    c = _chart(client, pid)
    assert [n["name"] for n in c["children"]] == ["Hair care", "Hands"]
    assert [n["footprint"] for n in c["children"]] == [pytest.approx(600), pytest.approx(50)]
    # Balm has no result: it is in no branch, and the table says why.
    assert sorted(x["name"] for x in _leaves(c["children"])) == ["Kids", "Mild", "Soap"]
    assert sum(x["footprint"] for x in _leaves(c["children"])) == pytest.approx(_view(client, pid)["whole"]["footprint"])
    hair = _chart(client, pid, node=c["children"][0]["id"])
    assert sum(n["footprint"] for n in hair["children"]) == pytest.approx(600)
    assert client.get(f"{API}/portfolios/{pid}/assortment/chart", params={"node": "x"}, headers=H).status_code == 404


def test_footprint_and_revenue_are_split_over_the_same_products(client, project):
    pid, _, _ = _set_up(client)
    c = _chart(client, pid)
    r = c["against_revenue"]
    assert (r["unit"], r["products"]) == ("EUR", 3)  # Balm's revenue is left out with its missing footprint
    assert [(x["name"], x["footprint"], x["revenue"]) for x in r["rows"]] == [
        ("Hair care", pytest.approx(600 / 650), pytest.approx(5000 / 5500)),
        ("Hands", pytest.approx(50 / 650), pytest.approx(500 / 5500))]
    assert _chart(client, pid, node=c["children"][1]["id"])["against_revenue"] is None  # one group is no comparison


def test_one_piece_of_each_needs_no_sales_figures(client, project):
    header = ["Article no", "Name", "Volume (ml)", "Category"]
    rows = [["A-1", "Mild", 250, "Hair care"], ["A-2", "Kids", 500, "Hair care"], ["A-3", "Soap", 100, "Hands"]]
    pid, _, _ = _set_up(client, rows=rows, header=header, marked={"Category": {"field": "category"}}, build=("Mild", "Kids"))
    assert _view(client, pid)["whole"]["footprint"] is None and _chart(client, pid)["children"] == []
    v = _view(client, pid, each=True)
    leaves = _leaves(_chart(client, pid, each=True)["children"])
    assert v["whole"]["counted"] == 2 and v["whole"]["reasons"] == {"no_result": 1}
    assert sum(x["footprint"] for x in leaves) == pytest.approx(v["whole"]["footprint"])


def test_one_piece_of_each_gives_no_sales_figure_away(client, project):
    sold, _, _ = _set_up(client)
    each = _view(client, sold, each=True)
    one = {x["name"]: x["footprint"] for x in _leaves(_chart(client, sold, each=True)["children"])}
    family = _view(client, sold, each=True, node=_view(client, sold, node=each["nodes"][0]["id"])["nodes"][0]["id"])
    for row in family["rows"]:
        assert row["units"] == 1 and row["footprint"] == row["per_piece"] == pytest.approx(one[row["name"]])
    assert each["whole"]["per_money"] == [] and _chart(client, sold, each=True)["against_revenue"] is None


def test_the_results_chart_has_a_point_per_result(client, project):
    pid, _, _ = _set_up(client)
    c, t = _chart(client, pid, "results"), _ok(client.get(f"{API}/portfolios/{pid}/results", headers=H))
    shown = {r["name"]: r["values"].get(c["method"]) for r in t["rows"]}
    assert {p["name"]: p["score"] for p in c["points"]} == {n: pytest.approx(v["score"]) for n, v in shown.items() if v}
    assert (c["products"], c["unit"], c["other_unit"], c["states"]) == (4, "kg CO2-Eq", 0, {"needs review": 3, "not built": 1})
    assert sum(c["lights"].values()) == 3
    mild = next(p for p in c["points"] if p["name"] == "Mild")
    assert mild["per_quantity"] == {"value": pytest.approx(mild["score"] / 0.25), "basis": "l"}
    water = _chart(client, pid, "results", method=json.dumps(WATER))
    assert water["method"] == json.dumps(WATER) and water["ranges"] == [] and len(water["points"]) == 3
    assert client.get(f"{API}/portfolios/{pid}/results/chart", params={"method": "x"}, headers=H).status_code == 404
