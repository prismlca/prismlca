"""Versions of a portfolio (orchestration/versions.py, version_view.py, version_compare.py): saving one changes no
model, what it holds stays as it was whatever happens to the portfolio, and a comparison states a difference only
where both numbers mean the same thing."""
from __future__ import annotations

import json

import pytest
from maintenance_model import background, build
from test_orchestration_confidential import MARKED, _import, _set_up
from test_orchestration_import import API, H, portfolio, products, run_import, xlsx
from test_orchestration_review import _build_all, _signals

from prism_lca.engine import model_archive, model_fingerprint, reservation
from prism_lca.engine.bootstrap import get_bd
from prism_lca.orchestration import store, version_state

HEADER = ["Article no", "Name", "Brand", "Category", "Volume (ml)"]
ROWS = [
    ["A-1", "Shampoo Mild", "Kleen", "Personal care > Hair care", 250],
    ["A-2", "Shampoo Kids", "Kleen", "Personal care > Hair care", 500],
    ["A-3", "Hand soap", "Kleen", "Personal care > Skin care", 300],
]
METHOD = ["test", "gwp"]
KEY = json.dumps(METHOD)
MILD, KIDS = "m-mild", "m-kids"


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def _calculated(pid: str, product_id: str, db: str, score: float, method_hash: str = "factors-1") -> None:
    """The model's results as a publication records them: its fingerprint, what it was built against, its method."""
    model_hash = model_fingerprint.Reader().model_hash_and_reads(db)[0]
    with store.writing() as conn:
        profile = conn.execute("SELECT id FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                               (pid,)).fetchone()[0]
        revision = conn.execute("SELECT current_revision_id FROM product WHERE id = ?", (product_id,)).fetchone()[0]
        dependency = json.dumps({"fingerprint": f"f-{score}", "product_revision": revision, "profile_revision": profile})
        signals = json.dumps({"reference": {"code": "fill", "amount": 1, "unit": "unit", "name": "filled bottle"},
                              "lead": METHOD, "results": [{"method": METHOD, "score": score, "unit": "kg CO2-Eq"}]})
        conn.execute("INSERT INTO binding (id, product_id, database, birth, state, product_revision_id, fingerprint, "
                     "dependency, signals, updated_at) VALUES (?, ?, ?, ?, 'needs_review', ?, ?, ?, ?, '2026-01-01') "
                     "ON CONFLICT(id) DO UPDATE SET fingerprint = excluded.fingerprint, dependency = "
                     "excluded.dependency, signals = excluded.signals, state = 'needs_review', updated_at = "
                     "'2026-01-02'",
                     (f"b-{db}", product_id, db, f"birth-{db}", revision, f"f-{score}", dependency, signals))
        conn.execute("DELETE FROM idx_result WHERE model = ?", (db,))
        row = {"model": db, "scenario": "", "demand": "1", "method": KEY, "score": score, "unit": "kg CO2-Eq",
               "fingerprint": f"f-{score}", "model_hash": model_hash, "method_hash": method_hash,
               "computed_at": "2026-01-01"}
        conn.execute(f"INSERT INTO idx_result ({', '.join(row)}) VALUES ({', '.join('?' * len(row))})", [*row.values()])


def _profile(client, pid, **changes) -> None:
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": dict(cur["body"], **changes), "confirm": True}, headers=H))


@pytest.fixture
def built(client, token, project):
    """Two shampoos with a calculated model, a hand soap without one: ``(portfolio, ids by name, source)``."""
    background()
    pid = portfolio(client)
    _, done = run_import(client, pid, xlsx(ROWS, HEADER))
    ids = {p["name"]: p["id"] for p in products(client, pid)}
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": [ids["Shampoo Mild"], ids["Shampoo Kids"]], "family": "Shampoo",
                          "state": "confirmed"}, headers=H))
    _profile(client, pid, background={"database": "bg"}, methods=[METHOD])
    for name, db, score in (("Shampoo Mild", MILD, 0.5), ("Shampoo Kids", KIDS, 0.8)):
        build(client, token, db=db)
        _calculated(pid, ids[name], db, score)
    return pid, ids, done["source_id"]


def _save(client, pid, name="v1_2026", note=""):
    return _ok(client.post(f"{API}/portfolios/{pid}/versions", json={"name": name, "note": note}, headers=H))


def _table(client, version_id, **params):
    return _ok(client.get(f"{API}/versions/{version_id}", params=params, headers=H))


def _open(client, version_id, product_id):
    return _ok(client.get(f"{API}/versions/{version_id}/products/{product_id}", headers=H))


def _whole(client, version_id, ids) -> list:
    return [_table(client, version_id), *(_open(client, version_id, i) for i in ids.values())]


def _compare(client, version_id, other="today", **params):
    made = _ok(client.get(f"{API}/versions/{version_id}/compare", params={"other": other}, headers=H))
    page = _ok(client.get(f"{API}/comparisons/{made['id']}", params={"everything": True, **params}, headers=H))
    return page, {r["name"]: r for r in page["rows"]}


def _change(client, token, db, value=2.0):
    _ok(client.post("/api/v1/params", json={"database": db, "name": "a", "amount": value}, headers=token))


def _count(table: str) -> int:
    with store.reading() as conn:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


# -- saving -----------------------------------------------------------------------------------------------------
def test_saving_changes_no_model_and_keeps_every_product(client, built):
    pid, ids, _ = built
    before = {db: model_fingerprint.compute(db) for db in (MILD, KIDS)}
    saved = _save(client, pid, note="Before the new list")
    assert {db: model_fingerprint.compute(db) for db in (MILD, KIDS)} == before
    assert (saved["products"], saved["models"]) == (3, 2) and saved["bytes"] > 0 and saved["unreadable"] == []
    assert reservation.status() is None
    table = _table(client, saved["id"])
    assert [(r["name"], r["model"], r["calculated"]) for r in table["rows"]] == [
        ("Shampoo Kids", KIDS, "current"), ("Shampoo Mild", MILD, "current"), ("Hand soap", None, None)]
    assert table["rows"][1]["results"][KEY] == {"score": 0.5, "unit": "kg CO2-Eq", "origin": "published",
                                                "method_hash": "factors-1"}
    assert table["rows"][2]["why_empty"]
    listed = _ok(client.get(f"{API}/portfolios/{pid}/versions", headers=H))
    assert [v["name"] for v in listed["versions"]] == ["v1_2026"] and listed["models"] == 2
    assert _ok(client.get(f"{API}/versions/progress", headers=H))["saving"] is False


def test_the_model_can_be_read_without_the_databases_it_drew_on(client, built):
    pid, ids, _ = built
    saved = _save(client, pid)
    item = _open(client, saved["id"], ids["Shampoo Mild"])
    assert item["background"]["database"] == "bg" and item["background"]["release"]
    first = item["content"]["processes"][0]
    assert first["code"] == "fill" and first["product"] == "filled bottle"
    electricity = next(e for e in first["exchanges"] if e["database"] == "bg")
    assert (electricity["name"], electricity["location"], electricity["unit"], electricity["amount"]) == (
        "market for electricity, low voltage", "DE", "kilowatt hour", 0.05)
    assert [(p["name"], p["formula"]) for p in sorted(item["content"]["parameters"], key=lambda p: p["name"])] == [
        ("a", None), ("b", "2*a")]
    # The library process it reaches is kept with its own inputs: the library can be edited later.
    assert item["content"]["linked"][0]["database"] == "lib"
    assert any(e["name"].startswith("market for polyethylene") for e in
               item["content"]["linked"][0]["processes"][0]["exchanges"])


def test_what_happens_later_changes_nothing_in_the_version(client, token, built):
    pid, ids, source = built
    saved = _save(client, pid)
    before = _whole(client, saved["id"], ids)
    _change(client, token, MILD)
    _calculated(pid, ids["Shampoo Mild"], MILD, 0.9)
    run_import(client, pid, xlsx([[*ROWS[0][:4], 400], ROWS[2]], HEADER), source_id=source)  # one changed, one gone
    _profile(client, pid, boundary="cradle-to-gate")
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": [ids["Shampoo Mild"]], "family": "Conditioner", "state": "confirmed"}, headers=H))
    bd = get_bd()
    part = bd.get_activity(("lib", "part"))
    part["name"] = "another part"
    part.save()
    assert _whole(client, saved["id"], ids) == before


def test_a_content_is_kept_once_whatever_was_recalculated(client, token, built):
    pid, ids, _ = built
    _save(client, pid)
    assert _count("portfolio_version_model") == 2
    from bw2data.parameters import Group

    for group in Group.select():  # what a recalculation leaves: the group's stamps, and nothing else
        group.fresh = not group.fresh
        group.save()
    second = _save(client, pid, "v2_2026")
    assert _count("portfolio_version_model") == 2 and second["bytes"] == 0
    _change(client, token, MILD)
    assert _save(client, pid, "v3_2026")["bytes"] > 0
    assert _count("portfolio_version_model") == 3


def test_the_archive_agrees_with_and_without_shared_reads(client, built):
    alone = model_archive.Archivist().capture(MILD)
    shared = model_archive.Archivist()
    shared.capture(KIDS)
    assert model_archive.key(shared.capture(MILD)) == model_archive.key(alone)
    from prism_lca.engine import restore_point

    assert alone["point"] == restore_point.capture(MILD)
    assert "Production" in json.dumps(alone["point"]["stores"]["tags"])


def test_a_first_format_archive_stays_readable():
    """Pinned: archives of format 1 are in saved versions. A new format adds a reader and leaves this test alone."""
    point = {"model": "m", "activities": [{"code": "p", "name": "filling", "product": "bottle", "location": "DE",
                                           "data": {"unit": "unit", "comment": "as built"}}],
             "exchanges": [{"input_database": "gone", "input_code": "x", "output_database": "m", "output_code": "p",
                            "type": "technosphere", "data": {"amount": 2.0, "formula": "2*a"}}],
             "parameters": {"database": [{"name": "a", "amount": 1.0, "formula": None, "data": {}}], "groups": []}}
    packed = model_archive.pack({"format": 1, "point": point, "linked": {}, "research": [],
                                 "names": {"gone": {"x": ["steel", "steel sheet", "kilogram", "RER", []]}}})
    read = model_archive.table(model_archive.unpack(packed), "p")
    exchange = read["processes"][0]["exchanges"][0]
    assert (exchange["name"], exchange["unit"], exchange["location"], exchange["amount"], exchange["formula"]) == (
        "steel", "kilogram", "RER", 2.0, "2*a")
    assert read["processes"][0]["comment"] == "as built" and read["parameters"][0]["name"] == "a"


def test_a_name_is_taken_once_and_a_portfolio_without_models_has_nothing_to_keep(client, built):
    pid, _ids, _ = built
    saved = _save(client, pid)
    again = client.post(f"{API}/portfolios/{pid}/versions", json={"name": " V1_2026 "}, headers=H)
    assert again.status_code == 409 and again.json()["error"]["code"] == "version_name_taken"
    renamed = _ok(client.post(f"{API}/versions/{saved['id']}", json={"name": "V1_2026", "note": "n"}, headers=H))
    assert (renamed["name"], renamed["note"], renamed["created_at"]) == ("V1_2026", "n", saved["created_at"])
    empty = client.post(f"{API}/portfolios/{portfolio(client, 'Empty')}/versions", json={"name": "v1"}, headers=H)
    assert empty.status_code == 409 and empty.json()["error"]["code"] == "version_empty"


def test_a_running_batch_run_refuses_a_version_and_a_version_says_what_holds_the_workspace(client, token, built,
                                                                                       monkeypatch):
    pid, _ids, _ = built
    held = reservation.acquire("Autumn")
    refused = client.post(f"{API}/portfolios/{pid}/versions", json={"name": "v1"}, headers=H)
    assert refused.status_code == 423 and _count("portfolio_version") == 0
    reservation.release(held["token"])
    said = []

    def write_meanwhile(*args):
        r = client.post("/api/v1/params", json={"database": MILD, "name": "a", "amount": 3.0}, headers=token)
        said.append((r.status_code, r.json()["error"]["message"]))
        return real(*args)

    real = version_state.collect
    monkeypatch.setattr(version_state, "collect", write_meanwhile)
    _save(client, pid)
    assert said[0][0] == 423 and "saving a version" in said[0][1] and "batch run" not in said[0][1]


def test_an_abort_leaves_nothing_and_a_change_meanwhile_refuses(client, built, monkeypatch):
    pid, _ids, _ = built
    real = version_state.collect

    def moved(conn, *args):
        conn.execute("UPDATE binding SET updated_at = '2027-01-01' WHERE database = ?", (MILD,))
        return real(conn, *args)

    monkeypatch.setattr(version_state, "collect", moved)
    refused = client.post(f"{API}/portfolios/{pid}/versions", json={"name": "v1"}, headers=H)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "version_changed"

    def dies(*_args):
        raise PermissionError("the disk went away")

    monkeypatch.setattr(version_state, "collect", dies)
    with pytest.raises(PermissionError):
        client.post(f"{API}/portfolios/{pid}/versions", json={"name": "v1"}, headers=H)
    assert _count("portfolio_version") == _count("portfolio_version_model") == 0
    assert reservation.status() is None
    monkeypatch.setattr(version_state, "collect", real)
    _save(client, pid)


def test_a_model_that_cannot_be_read_is_named_and_the_rest_is_saved(client, built):
    pid, ids, _ = built
    with store.writing() as conn:
        conn.execute("UPDATE binding SET database = 'no-such-model' WHERE database = ?", (KIDS,))
    saved = _save(client, pid)
    assert saved["unreadable"] == ["no-such-model"]
    assert _open(client, saved["id"], ids["Shampoo Kids"])["content"] is None
    assert _open(client, saved["id"], ids["Shampoo Mild"])["content"]


# -- the reminder, deleting, storage ----------------------------------------------------------------------------
def test_the_reminder_goes_by_what_changed_since_the_last_version(client, built):
    pid, _ids, _ = built

    def changed():
        return _ok(client.get(f"{API}/portfolios/{pid}/versions", headers=H))["changed"]

    assert changed() is True
    _save(client, pid)
    assert changed() is False
    with store.writing() as conn:
        conn.execute("UPDATE binding SET updated_at = '2099-01-01' WHERE database = ?", (MILD,))
    assert changed() is True


def test_freeing_space_leaves_versions_and_deleting_one_takes_only_its_own_models(client, token, built):
    pid, ids, _ = built
    first = _save(client, pid)
    _change(client, token, MILD)
    second = _save(client, pid, "v2_2026")
    before = _whole(client, first["id"], ids)
    shown = _ok(client.get(f"{API}/storage", headers=H))
    assert shown["versions"]["count"] == 2 and shown["versions"]["bytes"] > 0
    _ok(client.post(f"{API}/storage/free", json={}, headers=H))
    assert _whole(client, first["id"], ids) == before
    _ok(client.post(f"{API}/versions/{second['id']}/delete", headers=H))
    assert _count("portfolio_version_model") == 2 and _whole(client, first["id"], ids) == before
    assert client.get(f"{API}/versions/{second['id']}", headers=H).status_code == 404


def test_a_portfolio_takes_its_versions_with_it(client, built):
    pid, _ids, _ = built
    _save(client, pid)
    assert next(p for p in _ok(client.get(f"{API}/portfolios", headers=H))["portfolios"] if p["id"] == pid)["versions"] == 1
    r = client.post(f"{API}/portfolios/{pid}/delete", headers=H)
    if r.status_code in (404, 405):
        r = client.delete(f"{API}/portfolios/{pid}", headers=H)
    _ok(r)
    assert [_count(t) for t in ("portfolio_version", "portfolio_version_item", "portfolio_version_model")] == [0, 0, 0]


# -- a column withdrawn later -------------------------------------------------------------------------------------
def test_a_column_made_private_later_leaves_the_version_too_and_is_named(client, project):
    pid, ids, source = _set_up(client, marked={}, pilots_per_family=0)
    _build_all(client, pid, list(ids.values()), lambda n: _signals(0.25))
    saved = _save(client, pid)
    assert "zeppelin" in json.dumps(_open(client, saved["id"], ids["Shampoo Mild"]))
    _import(client, pid, source=source, marked=MARKED)
    held = json.dumps(_whole(client, saved["id"], ids)).lower()
    assert [s for s in ("918273", "645342", "777111", "888222", "zeppelin") if s in held] == []
    assert _table(client, saved["id"])["withdrawn"] == ["Buyer note", "Umsatz (EUR)"]


def test_sales_figures_are_no_part_of_a_version(client, project):
    pid, ids, _ = _set_up(client, pilots_per_family=0)
    _build_all(client, pid, list(ids.values()), lambda n: _signals(0.25))
    saved = _save(client, pid)
    with store.reading() as conn:
        rows = [tuple(r) for r in conn.execute("SELECT * FROM portfolio_version_item")]
    held = (json.dumps(rows) + json.dumps(_whole(client, saved["id"], ids))).lower()
    assert [s for s in ("918273", "645342", "777111", "888222", "zeppelin") if s in held] == []


# -- comparing ----------------------------------------------------------------------------------------------------
def test_an_unchanged_portfolio_differs_in_nothing(client, built):
    pid, _ids, _ = built
    page, rows = _compare(client, _save(client, pid)["id"])
    assert page["counts"] == {"products": 3, "new": 0, "gone": 0, "data": 0, "models": 0, "same": 3}
    assert [s["name"] for s in page["sides"]] == ["v1_2026", "Today"]
    assert rows["Shampoo Mild"]["results"][KEY]["difference"] == 0
    assert _compare(client, page["sides"][0]["id"], everything=False)[0]["total"] == 0


def test_changed_data_models_results_and_products_are_told(client, token, built):
    pid, ids, source = built
    saved = _save(client, pid)
    run_import(client, pid, xlsx([[*ROWS[0][:4], 400], ROWS[1], ["A-9", "Shower gel", "Kleen", "Personal care", 300]],
                                 HEADER), source_id=source)
    _change(client, token, MILD)
    _calculated(pid, ids["Shampoo Mild"], MILD, 0.75)
    page, rows = _compare(client, saved["id"])
    mild = rows["Shampoo Mild"]
    assert mild["fields"] and mild["model"] == "changed"
    assert (mild["results"][KEY]["difference"], mild["results"][KEY]["relative"]) == (0.25, 0.5)
    assert rows["Shampoo Kids"]["model"] == "same" and rows["Shampoo Kids"]["fields"] == []
    assert (rows["Shower gel"]["status"], rows["Hand soap"]["status"]) == ("new", "gone")
    assert (page["counts"]["new"], page["counts"]["gone"], page["counts"]["models"]) == (1, 1, 1)
    second = _save(client, pid, "v2_2026")  # newer first or last: the earlier one stands before
    backwards, _ = _compare(client, second["id"], saved["id"])
    assert [s["name"] for s in backwards["sides"]] == ["v1_2026", "v2_2026"]


@pytest.mark.parametrize(("case", "why"), [
    ("not recalculated", "The model changed after it was calculated"),
    ("functional unit", "Another functional unit"),
    ("boundary", "Another system boundary"),
    ("method", "The method’s factors changed"),
    ("unknown method", "The method’s factors are not on record"),
    ("unknown model", "Not on record whether the result is this model’s"),
    ("reference", "Another reference amount or unit"),
])
def test_no_difference_where_the_numbers_do_not_mean_the_same(client, token, built, case, why):
    pid, ids, _ = built
    saved = _save(client, pid)
    mild = ids["Shampoo Mild"]
    if case == "not recalculated":
        _change(client, token, MILD)
    elif case == "functional unit":
        _profile(client, pid, functional_unit={"primary": "1 use", "secondary": ""})
    elif case == "boundary":
        _profile(client, pid, boundary="cradle-to-gate")
    if case not in ("not recalculated", "unknown model"):
        _calculated(pid, mild, MILD, 0.75, {"method": "factors-2", "unknown method": None}.get(case, "factors-1"))
    with store.writing() as conn:
        if case == "reference":
            conn.execute("UPDATE binding SET signals = json_set(signals, '$.reference.amount', 2) WHERE database = ?", (MILD,))
        if case == "unknown model":
            conn.execute("UPDATE idx_result SET model_hash = NULL WHERE model = ?", (MILD,))
    result = _compare(client, saved["id"])[1]["Shampoo Mild"]["results"][KEY]
    assert (result["difference"], result["relative"], result["why"]) == (None, None, why)
    assert result["before"] == 0.5 and result["after"] is not None


def test_a_changed_process_of_my_processes_is_a_changed_model(client, built):
    pid, _ids, _ = built
    saved = _save(client, pid)
    part = next(e for e in get_bd().get_activity(("lib", "part")).technosphere())
    part["amount"] = 0.9
    part.save()
    page, rows = _compare(client, saved["id"], everything=False)
    assert rows["Shampoo Mild"]["model"] == "changed" and page["total"] == 2
    assert rows["Shampoo Mild"]["results"][KEY]["why"] == "The model changed after it was calculated"


def test_today_is_read_while_nothing_can_change(client, token, built, monkeypatch):
    pid, _ids, _ = built
    saved = _save(client, pid)
    said, real = [], version_state.collect

    def write_meanwhile(*args):
        said.append(client.post("/api/v1/params", json={"database": MILD, "name": "a", "amount": 3.0},
                                headers=token).status_code)
        return real(*args)

    monkeypatch.setattr(version_state, "collect", write_meanwhile)
    _compare(client, saved["id"])
    assert said == [423] and reservation.status() is None
    held = reservation.acquire("Autumn")
    assert client.get(f"{API}/versions/{saved['id']}/compare", headers=H).status_code == 409
    reservation.release(held["token"])


def test_a_kept_comparison_holds_no_column_made_private_since_and_goes_with_its_version(client, project):
    pid, ids, source = _set_up(client, marked={}, pilots_per_family=0)
    _build_all(client, pid, list(ids.values()), lambda n: _signals(0.25))
    saved = _save(client, pid)
    rows = [["A-1", "Shampoo Mild", "Kleen", 250, 918273, 1000, "zeppelin one, revised"]]
    _import(client, pid, rows=rows, source=source, marked={})
    made = _ok(client.get(f"{API}/versions/{saved['id']}/compare", headers=H))
    assert "zeppelin" in json.dumps(made)
    _import(client, pid, rows=rows, source=source, marked=MARKED)
    again = _ok(client.get(f"{API}/comparisons/{made['id']}", params={"everything": True}, headers=H))
    assert "zeppelin" not in json.dumps(again) and "918273" not in json.dumps(again)
    _ok(client.post(f"{API}/versions/{saved['id']}/delete", headers=H))
    assert client.get(f"{API}/comparisons/{made['id']}", headers=H).status_code == 404


def test_a_setting_nobody_wrote_down_does_not_count_as_equal(client, built):
    pid, ids, _ = built
    _profile(client, pid, stages=[])
    _calculated(pid, ids["Shampoo Mild"], MILD, 0.5)
    saved = _save(client, pid)
    _calculated(pid, ids["Shampoo Mild"], MILD, 0.6)
    result = _compare(client, saved["id"])[1]["Shampoo Mild"]["results"][KEY]
    assert (result["difference"], result["why"]) == (None, "Not on record for both: life-cycle stages")


def test_another_background_is_named_and_the_difference_stands(client, token, built):
    pid, ids, _ = built
    saved = _save(client, pid)
    bd = get_bd()
    bd.Database("bg2").write({("bg2", "x"): {"name": "x", "unit": "kilogram", "exchanges": []}})
    bd.databases["bg2"].update(prism_background={"provider": "test", "label": "bg2", "version": "2"},
                               prism_import_complete=True)
    bd.databases.flush()
    _profile(client, pid, background={"database": "bg2"})
    _calculated(pid, ids["Shampoo Mild"], MILD, 0.75)
    row = _compare(client, saved["id"])[1]["Shampoo Mild"]
    assert row["background"] == "bg → bg2" and row["results"][KEY]["difference"] == 0.25


def test_equal_numbers_that_cannot_be_compared_are_no_change(client, built):
    pid, _ids, _ = built
    with store.writing() as conn:
        conn.execute("UPDATE idx_result SET method_hash = NULL")
    page, rows = _compare(client, _save(client, pid)["id"])
    assert rows["Shampoo Mild"]["results"][KEY]["why"] and page["counts"]["same"] == 3


def test_versions_of_two_portfolios_are_not_compared(client, built):
    pid, _ids, _ = built
    saved = _save(client, pid)
    with store.writing() as conn:
        other = portfolio_row(conn)
    r = client.get(f"{API}/versions/{saved['id']}/compare", params={"other": other}, headers=H)
    assert r.status_code == 400 and r.json()["error"]["code"] == "version_other_portfolio"


def portfolio_row(conn) -> str:
    columns = [r[1] for r in conn.execute("PRAGMA table_info(portfolio)")]
    first = dict(conn.execute("SELECT * FROM portfolio LIMIT 1").fetchone())
    first.update(id="other", name="Other")
    conn.execute(f"INSERT INTO portfolio ({', '.join(columns)}) VALUES ({', '.join('?' * len(columns))})",
                 [first[c] for c in columns])
    conn.execute("INSERT INTO portfolio_version (id, portfolio_id, name, created_at, program, methods, counts) VALUES "
                 "('other-v', 'other', 'v1', '2026-01-01', '0', '[]', '{}')")
    return "other-v"


def test_a_workspace_without_the_mode_gets_no_file(client, project):
    assert not store.exists()
    assert client.get(f"{API}/versions/none", headers=H).status_code == 404
    assert client.get(f"{API}/versions/progress", headers=H).status_code == 200
    assert not store.exists()


# -- opening a model of then --------------------------------------------------------------------------------------
def test_a_model_of_then_opens_as_an_ordinary_model_and_outlives_the_version(client, token, built):
    pid, ids, _ = built
    saved = _save(client, pid)
    _change(client, token, MILD)
    now = model_fingerprint.compute(MILD)
    stored = _ok(client.get(f"{API}/versions/{saved['id']}/products/{ids['Shampoo Mild']}/model", headers=H))
    assert stored["model"] == MILD
    name = f"{MILD} (v1_2026)"
    _ok(client.post("/api/v1/databases/foreground/from-archive", headers=H,
                    json={"archive": stored["archive"], "name": name, "birth": "open-1"}))
    params = {p["name"]: p["amount"] for p in model_archive.Archivist().capture(name)["point"]["parameters"]["database"]}
    assert params["a"] == 1.0
    with store.reading() as conn:  # no product is bound to it
        assert conn.execute("SELECT COUNT(*) FROM binding WHERE database = ?", (name,)).fetchone()[0] == 0
    assert model_fingerprint.compute(MILD) == now
    _ok(client.post(f"{API}/versions/{saved['id']}/delete", headers=H))
    assert name in get_bd().databases
    none = client.get(f"{API}/versions/{saved['id']}/products/{ids['Shampoo Mild']}/model", headers=H)
    assert none.status_code == 404


def test_a_product_without_a_model_has_none_to_open(client, built):
    pid, ids, _ = built
    saved = _save(client, pid)
    r = client.get(f"{API}/versions/{saved['id']}/products/{ids['Hand soap']}/model", headers=H)
    assert r.status_code == 404 and r.json()["error"]["code"] == "version_no_model"
