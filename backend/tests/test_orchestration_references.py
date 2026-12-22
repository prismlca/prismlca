"""Reference values (orchestration/references.py, reference_check.py, reference_routes.py): a supplier value per
product, anchors per family and a researched literature range per family, each measured against the models at one
basis and scored as C; none of them reaches a briefing or a product's data, and none makes a model outdated."""
from __future__ import annotations

import json

import pytest
from test_orchestration_import import API, H, products, run_import, xlsx
from test_orchestration_review import (
    GWP,
    SHAMPOOS,
    _binding,
    _build_all,
    _ok,
    _queue,
    _setup,
    _signals,
)

from prism_lca.orchestration import store


def _scores(client, pid):
    return _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"]


def _signal_points(score, signal):
    return sum(r["points"] for r in score["reasons"] if r["signal"] == signal)


#: A method of the test workspace a profile can tick (GWP is not one): the lead indicator literature ranges are for.
MINE = ["Mine", "climate"]


def _mine(score, **kw):
    """Signals whose lead result is in MINE."""
    s = _signals(score, **kw)
    s["results"][0]["method"] = s["lead"] = MINE
    return s


def _tick(client, pid, **more):
    if client.post("/api/v1/lcia/method", json={"family": "Mine", "name": "climate", "unit": "kg CO2-Eq"},
                   headers=H).status_code not in (200, 409, 400):
        raise AssertionError("the test method could not be made")
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile",
                    json={"body": dict(cur["body"], methods=[MINE], **more), "confirm": True}, headers=H))


# -- supplier values -------------------------------------------------------------------------------------------
def test_a_supplier_value_is_checked_per_piece_and_never_briefed(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:2])
    value = {"method": GWP, "value": 0.2, "unit": "kg CO2-Eq", "tolerance": 1.5, "source": "Published PCF"}
    _ok(client.put(f"{API}/products/{by_name['Shampoo 1']}/supplier-value", json=value, headers=H))
    _ok(client.put(f"{API}/products/{by_name['Shampoo 2']}/supplier-value", json=dict(value, value=0.1), headers=H))
    pending = _queue(client, pid)["groups"]["references"]
    assert {c["reference_check"]["supplier"]["state"] for c in pending} == {"not_built"}
    before = _scores(client, pid)
    assert before[by_name["Shampoo 1"]]["supplier"]["source"] == "Published PCF"
    assert before[by_name["Shampoo 1"]]["supplier"]["per"] == "piece"
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    scores = _scores(client, pid)
    # 0.25 against 0.2 (×1.5 either way: 0.133 – 0.3): inside. Against 0.1 (0.067 – 0.15): 1.7× above → yellow alone.
    assert scores[by_name["Shampoo 1"]]["reference_check"]["supplier"]["state"] == "within"
    off = scores[by_name["Shampoo 2"]]
    assert off["reference_check"]["supplier"]["factor"] == pytest.approx(0.25 / 0.15)
    assert _signal_points(off, "reference") == 25 and off["light"] == "yellow"
    assert [c["name"] for c in _queue(client, pid)["groups"]["references"]][0] == "Shampoo 2"
    # The worker is never told: the briefing carries no supplier value.
    with store.reading() as conn:
        task_id = conn.execute("SELECT id FROM task WHERE product_id = ?", (by_name["Shampoo 2"],)).fetchone()[0]
    briefing = str(_ok(client.get(f"{API}/tasks/{task_id}/briefing", headers=H))).lower()
    assert "supplier" not in briefing and "published pcf" not in briefing
    assert client.put(f"{API}/products/{by_name['Shampoo 1']}/supplier-value", json=dict(value, value=0),
                      headers=H).status_code == 400
    _ok(client.delete(f"{API}/products/{by_name['Shampoo 2']}/supplier-value", headers=H))
    assert _signal_points(_scores(client, pid)[by_name["Shampoo 2"]], "reference") == 0


def test_a_supplier_value_compares_at_its_own_basis_and_unit(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:3])   # 250 ml each
    # Per piece in grams; per litre; in another quantity altogether.
    base = {"method": GWP, "tolerance": 1.2, "source": "Supplier sheet"}
    _ok(client.put(f"{API}/products/{by_name['Shampoo 1']}/supplier-value",
                   json=base | {"value": 250, "unit": "g CO2e"}, headers=H))
    _ok(client.put(f"{API}/products/{by_name['Shampoo 2']}/supplier-value",
                   json=base | {"value": 1.0, "unit": "kg CO2-Eq", "per": "l"}, headers=H))
    _ok(client.put(f"{API}/products/{by_name['Shampoo 3']}/supplier-value",
                   json=base | {"value": 0.25, "unit": "kg SO2-Eq"}, headers=H))
    # Shampoo 1 is modelled per litre (1.0 per l = 0.25 per 250 ml piece); Shampoo 2 per two pieces.
    _build_all(client, pid, list(by_name.values()),
               lambda n: _signals(1.0, unit="l", amount=1) if n == "Shampoo 1" else _signals(0.5, amount=2))
    checks = {n: _scores(client, pid)[i]["reference_check"]["supplier"] for n, i in by_name.items()}
    assert checks["Shampoo 1"]["state"] == "within" and checks["Shampoo 1"]["built"] == pytest.approx(250)
    assert checks["Shampoo 2"]["state"] == "within" and checks["Shampoo 2"]["built"] == pytest.approx(1.0)
    assert checks["Shampoo 3"]["state"] == "not_comparable" and "kg SO2-Eq" in checks["Shampoo 3"]["detail"]


# -- anchors --------------------------------------------------------------------------------------------------
def test_an_anchor_is_previewed_set_with_its_acceptance_and_scores_its_family(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:3])
    per_l = {"Shampoo 1": 0.25, "Shampoo 2": 0.3, "Shampoo 3": 1.0}   # 1.0, 1.2 and 4.0 per litre
    built = _build_all(client, pid, list(by_name.values()), lambda n: _signals(per_l[n]))
    bid = {n: _binding(client, b["task"]["id"])["id"] for n, b in built.items()}
    preview = _ok(client.get(f"{API}/models/{bid['Shampoo 1']}/anchor-preview", headers=H))
    assert preview["possible"] and preview["members"] == 3 and preview["median"] == pytest.approx(1.2)
    # Default tolerance ×2: the band 0.5 – 2.0 per litre leaves Shampoo 3 out.
    assert preview["off"] == 1 and preview["tolerance"] == 2.0 and not preview["accepted"]
    assert client.put(f"{API}/models/{bid['Shampoo 1']}/anchor", json={}, headers=H).status_code == 409
    out = _ok(client.put(f"{API}/models/{bid['Shampoo 1']}/anchor", json={"accept": True}, headers=H))
    assert out["anchor"]["active"] and _binding(client, built["Shampoo 1"]["task"]["id"])["state"] == "accepted"
    scores = _scores(client, pid)
    assert scores[bid and by_name["Shampoo 1"]]["reference_check"]["anchor"]["state"] == "is_anchor"
    assert scores[by_name["Shampoo 2"]]["reference_check"]["anchor"]["state"] == "within"
    three = scores[by_name["Shampoo 3"]]
    assert _signal_points(three, "reference") == 25 and three["light"] == "yellow"
    # Accepted with the anchor off: it stays accepted, the check still says so.
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": [bid["Shampoo 3"]]}, headers=H))
    assert _scores(client, pid)[by_name["Shampoo 3"]]["reference_check"]["anchor"]["state"] == "off"
    # A wider tolerance on the anchor takes it in.
    _ok(client.put(f"{API}/models/{bid['Shampoo 1']}/anchor", json={"tolerance": 5}, headers=H))
    assert _signal_points(_scores(client, pid)[by_name["Shampoo 3"]], "reference") == 0
    # The portfolio's default lives beside the thresholds: saving one keeps the other.
    _ok(client.put(f"{API}/portfolios/{pid}/anchor-tolerance", json={"anchor_tolerance": 3}, headers=H))
    _ok(client.put(f"{API}/portfolios/{pid}/review-settings", json={"red": 70, "yellow": 20}, headers=H))
    assert _ok(client.get(f"{API}/portfolios/{pid}/references", headers=H))["anchor_tolerance"] == 3
    # Accepted again since it was made the anchor: the anchor rests until it is made the anchor again.
    with store.writing() as conn:
        conn.execute("UPDATE binding SET accepted_at = '2030-01-01T18:00:00Z' WHERE id = ?", (bid["Shampoo 1"],))
    anchors = _ok(client.get(f"{API}/portfolios/{pid}/references", headers=H))["anchors"]
    assert not anchors[0]["active"] and "accepted again" in anchors[0]["rests"]
    assert "anchor" not in (_scores(client, pid)[by_name["Shampoo 2"]]["reference_check"] or {})


def test_anchors_form_one_band_and_a_family_off_it_as_a_whole_gets_a_hint(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:4])
    per_l = {"Shampoo 1": 0.25, "Shampoo 2": 0.5, "Shampoo 3": 1.0, "Shampoo 4": 1.0}   # 1, 2, 4, 4 per litre
    built = _build_all(client, pid, list(by_name.values()), lambda n: _signals(per_l[n]))
    bid = {n: _binding(client, b["task"]["id"])["id"] for n, b in built.items()}
    _ok(client.put(f"{API}/models/{bid['Shampoo 1']}/anchor", json={"accept": True, "tolerance": 1.1}, headers=H))
    hints = _ok(client.get(f"{API}/portfolios/{pid}/references", headers=H))["hints"]
    # Median 3.0 per litre against 0.91 – 1.1: the family as a whole lies 2.7× above.
    assert "2.7× above" in hints["Shampoo"]["detail"]
    _ok(client.put(f"{API}/models/{bid['Shampoo 2']}/anchor", json={"accept": True, "tolerance": 1.6}, headers=H))
    # The band is the hull of each anchor widened by its own tolerance: 1/1.1 … 2×1.6 = 3.2, so 4.0 is 1.25× above.
    check = _scores(client, pid)[by_name["Shampoo 3"]]["reference_check"]["anchor"]
    assert check["low"] == pytest.approx(1 / 1.1) and check["high"] == pytest.approx(3.2)
    assert check["factor"] == pytest.approx(1.25)


# -- literature ranges -----------------------------------------------------------------------------------------
def test_a_literature_range_is_researched_booked_and_scored(client, project):
    rows = [[f"S-{i}", f"Kleen Shampoo {i}", "Kleen", "Hair care", 250] for i in range(1, 4)]
    pid, _ = _setup(client, rows)
    by_name = {p["name"]: p["id"] for p in products(client, pid)}
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": list(by_name.values()), "family": "Kleen Shampoo", "state": "confirmed"},
                    headers=H))
    plan = _ok(client.get(f"{API}/portfolios/{pid}/research-plan", headers=H))["families"]
    assert plan[0]["why"] and "indicator" in plan[0]["why"]       # no indicator ticked: nothing to research
    _tick(client, pid)
    plan = _ok(client.get(f"{API}/portfolios/{pid}/research-plan", headers=H))["families"]
    # The brand is struck from what the search is told; the sizes and bases come from the products.
    assert plan[0]["asked"]["product_kind"] == "Shampoo" and plan[0]["asked"]["sizes"] == ["250 ml"]
    assert plan[0]["asked"]["bases"] == ["l"] and "Kleen" not in json.dumps(plan[0]["asked"])
    # 1.0, 4.0 and 5.0 per litre against 0.8 – 1.5: inside (B), 2.7× (no points), 3.3× (15).
    per_l = {"Kleen Shampoo 1": 0.25, "Kleen Shampoo 2": 1.0, "Kleen Shampoo 3": 1.25}
    built = _build_all(client, pid, list(by_name.values()), lambda n: _mine(per_l[n], open_findings=1))
    run = {"id": built["Kleen Shampoo 1"]["task"]["run_id"]}
    research = _ok(client.post(f"{API}/portfolios/{pid}/research", json={"family": "Kleen Shampoo",
                                                                         "run_id": run["id"]}, headers=H))
    # While it works, a second research of the family is refused: it would pay twice.
    twice = client.post(f"{API}/portfolios/{pid}/research", json={"family": "Kleen Shampoo"}, headers=H)
    assert twice.status_code == 400 and "being researched already" in twice.json()["error"]["message"]
    request = {"request_id": "req-1", "model": "m", "cost_usd": 0.12}
    first = _ok(client.post(f"{API}/research/{research['id']}/ledger", json=request, headers=H))
    again = _ok(client.post(f"{API}/research/{research['id']}/ledger", json=request, headers=H))
    # Booked into the run's spend once: a report seen twice is one booking.
    assert first["booked"] and not again["booked"] and again["spent_usd"] == pytest.approx(first["spent_usd"])
    with store.reading() as conn:
        workers = conn.execute("SELECT SUM(cost_usd) FROM attempt WHERE task_id IN (SELECT id FROM task WHERE "
                               "run_id = ?)", (run["id"],)).fetchone()[0]
    assert first["spent_usd"] == pytest.approx(workers + 0.12)
    # Its own total comes with its end: what the bookings miss (one that failed on the way) is added once, and a
    # booking arriving after the end is kept on record without counting again.
    _ok(client.post(f"{API}/research/{research['id']}/finish", json={
        "outcome": "found", "paragraph": "Two studies of rinse-off shampoo.", "cost_usd": 0.2,
        "ranges": [{"basis": "l", "low": 0.8, "high": 1.5, "n": 2, "unit": "kg CO2-Eq"}]}, headers=H))
    late = _ok(client.post(f"{API}/research/{research['id']}/ledger",
                           json={"request_id": "req-2", "model": "m", "cost_usd": 0.05}, headers=H))
    assert late["booked"] and late["spent_usd"] == pytest.approx(first["spent_usd"] + 0.08)
    with store.reading() as conn:
        assert conn.execute("SELECT cost_usd FROM literature_range WHERE id = ?",
                            (research["id"],)).fetchone()[0] == pytest.approx(0.2)
    assert client.post(f"{API}/research/{research['id']}/finish", json={"outcome": "none"},
                       headers=H).status_code == 409
    # Nothing left to research for the family while the range fits; a failed research keeps it current.
    assert _ok(client.get(f"{API}/portfolios/{pid}/research-plan", headers=H))["families"] == []
    failed = _ok(client.post(f"{API}/portfolios/{pid}/research", json={"family": "Kleen Shampoo"}, headers=H))
    _ok(client.post(f"{API}/research/{failed['id']}/finish", json={"outcome": "failed", "note": "x"}, headers=H))
    overview = _ok(client.get(f"{API}/portfolios/{pid}/references", headers=H))["families"]["Kleen Shampoo"]
    assert overview["current"]["id"] == research["id"] and overview["latest"]["outcome"] == "failed"

    scores = _scores(client, pid)
    inside = scores[by_name["Kleen Shampoo 1"]]
    # Its one open finding, of no known grade, gives 2: the bonus takes the priority to 0, not below.
    assert _signal_points(inside, "reference_bonus") == -5 and inside["priority"] == 0
    assert _signal_points(scores[by_name["Kleen Shampoo 2"]], "reference") == 0
    assert _signal_points(scores[by_name["Kleen Shampoo 3"]], "reference") == 15
    # For the reviewer: the range of the profile the run was planned with, the model's result put per litre.
    with store.reading() as conn:
        task_id = conn.execute("SELECT id FROM task WHERE product_id = ? ORDER BY updated_at DESC",
                               (by_name["Kleen Shampoo 3"],)).fetchone()[0]
    seen = _ok(client.get(f"{API}/tasks/{task_id}/reference-range", params={
        "method": json.dumps(MINE), "score": 1.25, "amount": 1, "unit": "unit", "result_unit": "kg CO2-Eq"},
        headers=H))
    assert seen["range"]["basis"] == "l" and seen["built"] == pytest.approx(5.0)
    assert seen["factor"] == pytest.approx(5.0 / 1.5)
    other = _ok(client.get(f"{API}/tasks/{task_id}/reference-range", params={
        "method": json.dumps(["Other"]), "score": 1.0}, headers=H))
    assert other["range"] is None
    # A profile with another boundary: the range no longer fits, so it counts nothing until researched again.
    _tick(client, pid, boundary="cradle-to-gate")
    assert _signal_points(_scores(client, pid)[by_name["Kleen Shampoo 3"]], "reference") == 0
    assert [f["family"] for f in _ok(client.get(f"{API}/portfolios/{pid}/research-plan", headers=H))["families"]] \
        == ["Kleen Shampoo"]


def test_a_range_from_one_study_counts_with_fewer_points_and_earns_no_bonus(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:2])
    _tick(client, pid)
    research = _ok(client.post(f"{API}/portfolios/{pid}/research", json={"family": "Shampoo"}, headers=H))
    _ok(client.post(f"{API}/research/{research['id']}/finish", json={
        "outcome": "found", "ranges": [{"basis": "l", "low": 0.1, "high": 0.2, "n": 1, "unit": "kg CO2-Eq"}]},
        headers=H))
    # 250 ml each: 1.0 per piece is 4 per litre, 20 times the upper end; 0.04 per piece is 0.16, inside.
    _build_all(client, pid, list(by_name.values()), lambda n: _mine(1.0 if n == "Shampoo 1" else 0.04))
    scores = _scores(client, pid)
    off = scores[by_name["Shampoo 1"]]
    assert off["reference_check"]["literature"]["factor"] == pytest.approx(20)
    assert "One study alone counts with fewer points" in off["reference_check"]["literature"]["detail"]
    assert _signal_points(off, "reference") == 20   # two studies: 30
    assert _signal_points(scores[by_name["Shampoo 2"]], "reference_bonus") == 0


def test_a_range_from_upper_bounds_only_is_open_below(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:2])
    _tick(client, pid)
    research = _ok(client.post(f"{API}/portfolios/{pid}/research", json={"family": "Shampoo"}, headers=H))
    _ok(client.post(f"{API}/research/{research['id']}/finish", json={
        "outcome": "found", "ranges": [{"basis": "l", "low": None, "high": 1.0, "n": 2, "unit": "kg CO2-Eq",
                                        "approx": True}]}, headers=H))
    # 4 per litre lies 4 times above "at most 1"; 0.01 per piece (0.04 per litre) lies on the open side, inside.
    _build_all(client, pid, list(by_name.values()), lambda n: _mine(1.0 if n == "Shampoo 1" else 0.01))
    scores = _scores(client, pid)
    off = scores[by_name["Shampoo 1"]]["reference_check"]["literature"]
    assert off["factor"] == pytest.approx(4) and off["low"] is None and off["approx"] is True
    assert "of at most 1 " in off["detail"] and "approximated" in off["detail"] and "above its upper" in off["detail"]
    assert _signal_points(scores[by_name["Shampoo 1"]], "reference") == 15
    low = scores[by_name["Shampoo 2"]]
    assert low["reference_check"]["literature"]["state"] == "within"
    # Inside a range open below says nothing about a result far under the studies: no bonus.
    assert _signal_points(low, "reference_bonus") == 0
    with store.reading() as conn:
        task_id = conn.execute("SELECT id FROM task WHERE product_id = ? ORDER BY updated_at DESC",
                               (by_name["Shampoo 1"],)).fetchone()[0]
    seen = _ok(client.get(f"{API}/tasks/{task_id}/reference-range", params={
        "method": json.dumps(MINE), "score": 1.0, "amount": 1, "unit": "unit", "result_unit": "kg CO2-Eq"},
        headers=H))
    assert seen["factor"] == pytest.approx(4) and seen["above"] is True


def test_a_range_open_on_both_sides_or_upside_down_is_dropped(client, project):
    pid, _ = _setup(client, SHAMPOOS[:1])
    _tick(client, pid)
    for bad in ({"low": None, "high": None}, {"low": 2.0, "high": 1.0}):
        research = _ok(client.post(f"{API}/portfolios/{pid}/research", json={"family": "Shampoo"}, headers=H))
        done = _ok(client.post(f"{API}/research/{research['id']}/finish", json={
            "outcome": "found", "ranges": [{"basis": "l", "n": 2, "unit": "kg CO2-Eq", **bad}]}, headers=H))
        assert done["outcome"] == "none" and done["ranges"] == []


def test_a_worker_cannot_rest_a_value_on_a_study_of_its_familys_range(client, project):
    from test_orchestration_knowledge import _in_hand, _write

    pid, by_name = _setup(client, SHAMPOOS[:1])
    _tick(client, pid)
    research = _ok(client.post(f"{API}/portfolios/{pid}/research", json={"family": "Shampoo"}, headers=H))
    study = {"citation": "Golsteijn 2015", "url": "https://link.example.org/article/10.1007/s11367-015-0949-2",
             "address": "https://link.example.org/article/10.1007/s11367-015-0949-2",
             "doi": "10.1007/s11367-015-0949-2", "counted": True}
    _ok(client.post(f"{API}/research/{research['id']}/finish", json={
        "outcome": "found", "studies": [study, dict(study, citation="Other 2020", doi="", url="https://www.agency"
                                                    ".example.eu/report.pdf", address="", counted=False),
                                        dict(study, citation="Agency 2021", doi="", url="https://www.agency.example.eu/",
                                             address="https://www.agency.example.eu/")],
        "ranges": [{"basis": "l", "low": 0.8, "high": 1.5, "n": 2, "unit": "kg CO2-Eq"}]}, headers=H))
    held = _in_hand(client, pid, list(by_name.values()))[0]
    # By its DOI (also on a publisher's page that goes on after it) or its address without the scheme: refused.
    for basis in ("Per doi:10.1007/S11367-015-0949-2, table 3.", "link.example.org/article/10.1007/s11367-015-0949-2",
                  "https://other.example.com/10.1007/s11367-015-0949-2/fulltext", "See https://agency.example.eu/."):
        refused = _write(client, held["attempt"], topic="Surfactant share", statement="15 %", basis=basis)
        assert refused["code"] == "cites_literature_range" and "literature range" in refused["refused"], basis
    # Another page of a site a study sits on, a study the program did not count, a longer DOI: its own sources.
    for topic, statement, basis in (
            ("Bottle mass", "28 g HDPE", "https://www.agency.example.eu/detergents/2022.pdf"),
            ("Cap material", "Polypropylene", "Agency report, http://agency.example.eu/report.pdf"),
            ("Fragrance share", "1 % by mass", "doi:10.1007/s11367-015-09491")):
        assert "entry" in _write(client, held["attempt"], topic=topic, statement=statement, basis=basis), basis
    r = client.post(f"{API}/attempts/{held['attempt']}/assumptions", headers=H, json={
        "target": {"kind": "parameter", "database": held["database"], "name": "w_sles"},
        "statement": "15 % surfactant", "basis": "Golsteijn, https://doi.org/10.1007/s11367-015-0949-2"})
    assert r.status_code == 400 and "Golsteijn 2015" in r.json()["error"]["message"]
    # Its own source passes.
    assert "entry" in _write(client, held["attempt"], topic="Surfactant share", statement="15 %",
                             basis="Supplier recipe sheet.")


# -- import, deletion, restart ----------------------------------------------------------------------------------
SUPPLIER_HEADER = ["Article no", "Name", "Brand", "Category", "Volume (ml)", "PCF", "PCF unit", "PCF source"]
SUPPLIER_MAP = {"PCF": {"field": "supplier_value"}, "PCF unit": {"field": "supplier_unit"},
                "PCF source": {"field": "supplier_source"}}


def _supplier_import(client, pid, rows, source_id=None):
    from test_orchestration_import import mapping_for, upload

    uid = upload(client, pid, xlsx(rows, SUPPLIER_HEADER))
    mapping = mapping_for(client, pid, uid, source_id)
    mapping["columns"].update(SUPPLIER_MAP)
    body = {"upload_id": uid, "source_id": source_id, "mapping": mapping}
    preview = _ok(client.post(f"{API}/portfolios/{pid}/preview", json=body, headers=H))
    return preview, _ok(client.post(f"{API}/portfolios/{pid}/import", json=body, headers=H)), mapping


def test_supplier_columns_are_kept_apart_from_the_product_data(client, project):
    from test_orchestration_import import portfolio

    pid = portfolio(client)
    run_import(client, pid, xlsx([["X-0", "Seed", "K", "Hair care", 100, 1, "kg CO2-Eq", "x"]], SUPPLIER_HEADER))
    _tick(client, pid)
    rows = [["S-1", "Shampoo 1", "Kleen", "Hair care", 250, 0.31, "kg CO2-Eq", "Supplier PCF 2026"],
            ["S-2", "Shampoo 2", "Kleen", "Hair care", 250, None, None, None]]
    preview, done, mapping = _supplier_import(client, pid, rows)
    assert preview["stats"]["supplier"] == 1 and done["supplier"]["written"] == 1
    by_name = {p["name"]: p["id"] for p in products(client, pid)}
    detail = _ok(client.get(f"{API}/portfolios/{pid}/products/{by_name['Shampoo 1']}", headers=H))
    text = json.dumps({k: detail[k] for k in ("fields", "provenance", "raw")})
    assert "0.31" not in text and "Supplier PCF" not in text
    supplier = _scores(client, pid)[by_name["Shampoo 1"]]["supplier"]
    assert supplier["value"] == 0.31 and supplier["method"] == MINE and supplier["origin"] == "import"
    # Only the supplier value changed: every product unchanged, the value updated all the same.
    rows[0][5] = 0.29
    preview, done, _ = _supplier_import(client, pid, rows, done["source_id"])
    assert preview["stats"]["changed"] == 0 and _scores(client, pid)[by_name["Shampoo 1"]]["supplier"]["value"] == 0.29
    # A person's value is theirs: a later delivery leaves it.
    _ok(client.put(f"{API}/products/{by_name['Shampoo 1']}/supplier-value",
                   json={"method": GWP, "value": 0.4, "unit": "kg CO2-Eq", "source": "Own LCA"}, headers=H))
    _supplier_import(client, pid, rows, done["source_id"])
    assert _scores(client, pid)[by_name["Shampoo 1"]]["supplier"]["value"] == 0.4
    # A supplier column never identifies a product.
    from test_orchestration_import import upload

    uid = upload(client, pid, xlsx(rows, SUPPLIER_HEADER))
    bad = client.post(f"{API}/portfolios/{pid}/preview",
                      json={"upload_id": uid, "source_id": None, "mapping": mapping | {"key": ["supplier_value"]}},
                      headers=H)
    assert bad.status_code == 400 and "never identifies" in bad.text


def test_a_supplier_value_that_reads_two_ways_is_asked_for_and_read_as_answered(client, project):
    from test_orchestration_import import mapping_for, portfolio, upload

    pid = portfolio(client)
    run_import(client, pid, xlsx([["X-0", "Seed", "K", "Hair care", 100, 1, "kg CO2-Eq", "x"]], SUPPLIER_HEADER))
    _tick(client, pid)

    def send(what, cells, fmt=None, source_id=None):
        rows = [[f"S-{i}", f"Shampoo {i}", "Kleen", "Hair care", 250, cell, "kg CO2-Eq", "PCF"]
                for i, cell in enumerate(cells, 1)]
        uid = upload(client, pid, xlsx(rows, SUPPLIER_HEADER))
        mapping = mapping_for(client, pid, uid, source_id)
        mapping["columns"].update({k: dict(mapping["columns"][k], **v) if source_id else v
                                   for k, v in SUPPLIER_MAP.items()})
        if fmt:
            mapping["columns"]["PCF"] = {"field": "supplier_value", "number_format": fmt, "number_format_upload": uid}
        return client.post(f"{API}/portfolios/{pid}/{what}", headers=H,
                           json={"upload_id": uid, "source_id": source_id, "mapping": mapping})

    def values():
        scores = _scores(client, pid)
        return {p["key"]: (scores[p["id"]]["supplier"] or {}).get("value")
                for p in products(client, pid) if p["key"].startswith("S-")}

    # No cell shows its decimal sign: refused before anything is written, a negative value too.
    for cells in (["2.500", "300"], ["-2.500", "300"]):
        for what in ("preview", "import"):
            refused = send(what, cells)
            assert refused.status_code == 400 and "Choose the number format for 'PCF'" in refused.text
    assert values() == {}
    done = _ok(send("import", ["2.500", "-1.250"], "decimal_comma"))
    assert done["supplier"] == {"written": 2, "skipped": 0, "skipped_rows": []}
    assert values() == {"S-1": 2500, "S-2": -1250}
    # The next delivery is read as the last one was, and the products themselves are unchanged.
    done = _ok(send("import", ["3.500", "-1.250"], source_id=done["source_id"]))
    assert done["stats"]["changed"] == 0 and values() == {"S-1": 3500, "S-2": -1250}
    # A file that writes the other way is asked for again.
    changed = send("preview", ["3.500", "0.5"], source_id=done["source_id"])
    assert changed.status_code == 400 and "was read with a decimal comma last time" in changed.text
    # A list whose cells show the sign needs no answer.
    done = _ok(send("import", ["2.500", "0,5"]))
    assert done["supplier"]["written"] == 2


def test_a_portfolio_with_reference_values_is_deleted_whole_and_a_restart_fails_a_running_research(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:2])
    _tick(client, pid)
    _ok(client.put(f"{API}/products/{by_name['Shampoo 1']}/supplier-value",
                   json={"method": GWP, "value": 0.3, "unit": "kg CO2-Eq", "source": "PCF"}, headers=H))
    built = _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    _ok(client.put(f"{API}/models/{_binding(client, built['Shampoo 1']['task']['id'])['id']}/anchor",
                   json={"accept": True}, headers=H))
    research = _ok(client.post(f"{API}/portfolios/{pid}/research", json={"family": "Shampoo"}, headers=H))
    _ok(client.post(f"{API}/research/{research['id']}/ledger", json={"request_id": "r", "cost_usd": 0.1}, headers=H))
    assert _ok(client.post(f"{API}/runs/sweep", headers=H))["researches"] == 1
    latest = _ok(client.get(f"{API}/portfolios/{pid}/references", headers=H))["families"]["Shampoo"]["latest"]
    assert latest["outcome"] == "failed" and latest["cost_usd"] == pytest.approx(0.1)
    _ok(client.post(f"{API}/portfolios/{pid}/delete", headers=H))
    with store.reading() as conn:
        for table in ("supplier_value", "literature_range", "reference_ledger", "anchor"):
            assert conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0] == 0


def test_a_canary_becomes_the_products_supplier_value(tmp_path):
    import sqlite3

    from prism_lca.orchestration import schema

    conn = sqlite3.connect(tmp_path / "o.db")
    conn.row_factory = sqlite3.Row
    for sql in schema.MIGRATIONS[:10]:
        conn.executescript(sql)
    conn.execute("INSERT INTO portfolio (id, name, created_at) VALUES ('p', 'P', 'now')")
    conn.execute("INSERT INTO source (id, portfolio_id, adapter, label, mapping, created_at) VALUES "
                 "('s', 'p', 'file', 'l', '{}', 'now')")
    canary = {"method": GWP, "value": 0.2, "unit": "kg CO2-Eq", "tolerance": 0.5, "source": "PCF",
              "set_at": "2026-12-01T18:00:00Z", "set_by": "you"}
    conn.execute("INSERT INTO product (id, portfolio_id, source_id, external_key, canary) VALUES ('a', 'p', 's', 'A', ?)",
                 (json.dumps(canary),))
    conn.execute("INSERT INTO product (id, portfolio_id, source_id, external_key, canary) VALUES ('b', 'p', 's', 'B', ?)",
                 (json.dumps(canary | {"value": 0}),))
    conn.executescript(schema.MIGRATIONS[10])
    rows = conn.execute("SELECT * FROM supplier_value").fetchall()
    assert [r["product_id"] for r in rows] == ["a"]
    assert rows[0]["per"] == "piece" and rows[0]["tolerance"] == 1.5 and json.loads(rows[0]["method"]) == GWP
