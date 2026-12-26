"""Sales figures and private columns (orchestration/confidential.py): no language model ever sees them, new figures
change no product, and the best seller of a family is its first pilot and in the review sample."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from test_orchestration_import import (
    API,
    H,
    inspect,
    mapping_for,
    portfolio,
    products,
    upload,
    xlsx,
)
from test_orchestration_review import _build_all, _ok, _queue, _signals

from prism_lca.orchestration import best_seller, confidential, pilots, precedents, store
from prism_lca.orchestration.normalize import figure_text, normalize

HEADER = ["Article no", "Name", "Brand", "Volume (ml)", "Umsatz (EUR)", "Units sold", "Buyer note"]
#: Values no other part of a list or a model holds, as a request would write them.
SENTINELS = ("918273", "645342", "777111", "888222", "zeppelin")
ROWS = [
    ["A-1", "Shampoo Mild", "Kleen", 250, 918273, 1000, "zeppelin one"],
    ["A-2", "Shampoo Kids", "Kleen", 300, 5000, 645342, "zeppelin two"],
    ["A-3", "Shampoo Sport", "Kleen", 280, 777111, 888222, "zeppelin three"],
]
MARKED = {"Umsatz (EUR)": {"field": "sales_revenue"}, "Units sold": {"field": "units_sold"},
          "Buyer note": {"field": "private"}}


def _import(client, pid, rows=ROWS, source=None, marked=MARKED, header=HEADER, expect=200, **changes):
    uid = upload(client, pid, xlsx(rows, header))
    mapping = mapping_for(client, pid, uid, source, **changes)
    mapping["columns"].update(marked)
    body = {"upload_id": uid, "source_id": source, "mapping": mapping}
    preview = client.post(f"{API}/portfolios/{pid}/preview", json=body, headers=H)
    done = client.post(f"{API}/portfolios/{pid}/import", json=body, headers=H)
    assert preview.status_code == done.status_code == expect, done.text
    return (preview.json(), done.json()) if expect == 200 else done.json()


def _set_up(client, marked=MARKED, rows=ROWS, **profile):
    pid = portfolio(client)
    _, done = _import(client, pid, rows, marked=marked)
    by_name = {p["name"]: p["id"] for p in products(client, pid)}
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": list(by_name.values()), "family": "Shampoo", "state": "confirmed"}, headers=H))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile",
                    json={"body": dict(cur["body"], background={"database": ""}, **profile)}, headers=H))
    return pid, by_name, done["source_id"]


def _product(client, pid, product_id):
    return _ok(client.get(f"{API}/portfolios/{pid}/products/{product_id}", headers=H))


def _states(pid):
    with store.reading() as conn:
        return [r[0] for r in conn.execute("SELECT b.state FROM binding b JOIN product p ON p.id = b.product_id "
                                           "WHERE p.portfolio_id = ?", (pid,))]


def _seen_by_models(client, pid):
    """Everything the main process reads to write a prompt, as one text."""
    with store.reading() as conn:
        tasks = [r[0] for r in conn.execute("SELECT t.id FROM task t JOIN run r ON r.id = t.run_id WHERE "
                                            "r.portfolio_id = ?", (pid,))]
        stored = [dict(r) for r in conn.execute("SELECT raw, normalized, provenance FROM product_revision")]
        stored += [dict(r) for r in conn.execute("SELECT external_key, family_key FROM product")]
        stored += [dict(r) for r in conn.execute("SELECT plan, note FROM task")]
        stored += [dict(r) for r in conn.execute("SELECT stale_reason, dependency FROM binding")]
    ids = [p["id"] for p in products(client, pid)]
    base = f"{API}/portfolios/{pid}"
    out = [stored, *(_ok(client.get(f"{API}/tasks/{t}/briefing", headers=H)) for t in tasks),
           _ok(client.get(f"{API}/filter", headers=H)),
           _ok(client.post(f"{base}/runs/plan", json={"product_ids": ids}, headers=H)),
           _ok(client.get(f"{base}/families", headers=H)), _queue(client, pid),
           _ok(client.get(f"{base}/scores", headers=H))]
    return json.dumps(out, ensure_ascii=False).lower()


def _assert_unseen(client, pid):
    text = _seen_by_models(client, pid)
    assert [s for s in SENTINELS if s in text] == [], "a confidential value reached something a model is briefed from"


# -- no model sees them ----------------------------------------------------------------------------------------
def test_no_value_reaches_what_models_are_briefed_from(client, project):
    pid, by_name, _ = _set_up(client, pilots_per_family=1)
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    _assert_unseen(client, pid)
    shown = _product(client, pid, by_name["Shampoo Mild"])["confidential"]
    assert shown == {"revenue": {"value": 918273.0, "unit": "EUR"}, "units": {"value": 1000.0, "unit": None},
                     "columns": {"Buyer note": "zeppelin one"}}


def test_only_code_that_may_read_them_asks_for_them():
    """Whoever adds a reader checks that nothing it returns goes into a text a language model reads, then lists it."""
    allowed = {"confidential.py", "schema.py", "importer.py", "pilots.py", "review.py", "portfolios.py", "assortment.py"}
    folder = Path(confidential.__file__).parent
    readers = {p.name for p in folder.parent.rglob("*.py")
               if re.search(r"^\s*(?:from .*import .*\bconfidential\b|confidential,$)|confidential_value|"
                            r"orchestration\.confidential\b", p.read_text(encoding="utf-8"), re.M)}
    assert readers <= allowed, (
        f"{sorted(readers - allowed)} read sales figures or private columns. No language model may ever see them: if "
        "nothing of it reaches a prompt, a briefing or a tool's answer, add the file here; otherwise do not read them.")


def test_a_column_marked_later_leaves_the_stored_product_data_and_no_model_goes_stale(client, project):
    pid, by_name, source = _set_up(client, marked={}, pilots_per_family=0)
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    assert "zeppelin" in _seen_by_models(client, pid)  # an extra field is product data
    before = _states(pid)
    preview, _ = _import(client, pid, source=source)
    assert preview["stats"]["changed"] == 0 and preview["stats"]["sales"] == 3
    assert preview["withdrawn"] == ["Buyer note", "Umsatz (EUR)"]
    assert _states(pid) == before and "stale" not in before
    _assert_unseen(client, pid)
    preview, _ = _import(client, pid, source=source)
    assert preview["stats"]["unchanged"] == 3 and preview["stats"]["sales"] == 0 and preview["withdrawn"] == []


def test_a_column_that_fed_a_real_field_changes_the_product_and_is_taken_out_all_the_same(client, project):
    pid, by_name, source = _set_up(client, marked={**MARKED, "Units sold": {"field": "count", "unit": "St"}},
                                   pilots_per_family=0)
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    preview, _ = _import(client, pid, source=source)
    assert preview["stats"]["changed"] == 3 and set(_states(pid)) == {"stale"}
    _assert_unseen(client, pid)


def test_a_waiting_task_does_not_go_on_in_a_chat_that_holds_the_column(client, project):
    pid, by_name, source = _set_up(client, marked={}, pilots_per_family=0)
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    with store.writing() as conn:
        conn.execute("UPDATE task SET state = 'needs_attention', chat_id = 'old' WHERE product_id = ?", (by_name["Shampoo Kids"],))
        conn.execute("UPDATE task SET chat_id = 'done' WHERE product_id = ?", (by_name["Shampoo Mild"],))
    _import(client, pid, source=source)
    with store.reading() as conn:
        chats = {r[0]: r[1] for r in conn.execute("SELECT product_id, chat_id FROM task")}
    assert chats[by_name["Shampoo Kids"]] is None and chats[by_name["Shampoo Mild"]] == "done"


def test_a_product_the_delivery_lacks_loses_the_field_too_and_its_model_goes_stale(client, project):
    pid, by_name, source = _set_up(client, marked={"Units sold": {"field": "count", "unit": "St"},
                                                   "Buyer note": {"field": "category"}}, pilots_per_family=0)
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    _import(client, pid, ROWS[:1], source)
    assert set(_states(pid)) == {"stale"}
    gone = _product(client, pid, by_name["Shampoo Sport"])
    assert gone["revisions"] == 2 and gone["delivery"] == "missing"
    assert "zeppelin" not in json.dumps(_ok(client.get(f"{API}/portfolios/{pid}/tree", headers=H)))
    _assert_unseen(client, pid)


def test_a_name_from_a_column_marked_private_gives_way_to_the_key(client, project):
    pid, by_name, source = _set_up(client, marked={"Buyer note": {"field": "name"}, "Name": {"field": "extra"}})
    _import(client, pid, ROWS[:1], source, {**MARKED, "Name": {"field": "name"}})
    assert {p["name"] for p in products(client, pid)} == {"Shampoo Mild", "A-2", "A-3"}
    _assert_unseen(client, pid)


def test_a_waiting_chat_is_left_after_a_delivery_without_the_column_as_well(client, project):
    pid, by_name, source = _set_up(client, marked={}, pilots_per_family=0)
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    with store.writing() as conn:
        conn.execute("UPDATE task SET state = 'waiting_for_decision', chat_id = 'old'")
    _import(client, pid, [r[:6] for r in ROWS], source, {}, HEADER[:6])
    _import(client, pid, source=source)
    with store.reading() as conn:
        assert {r[0] for r in conn.execute("SELECT chat_id FROM task")} == {None}


def test_another_list_s_waiting_task_leaves_its_chat_and_a_kept_precedent_its_name(client, project):
    pid, by_name, source = _set_up(client, marked={"Buyer note": {"field": "name"}, "Name": {"field": "extra"}},
                                   pilots_per_family=0)
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    _import(client, pid, [["B-1", "Shower gel", "Kleen", 250, 1, 1, "plain"]])  # a second list
    other = next(p["id"] for p in products(client, pid) if p["name"] == "Shower gel")
    with store.writing() as conn:
        b = conn.execute("SELECT id, database FROM binding WHERE product_id = ?", (by_name["zeppelin one"],)).fetchone()
        task = conn.execute("SELECT id FROM task WHERE product_id = ?", (by_name["zeppelin two"],)).fetchone()[0]
        plan = {"start": {"strategy": "new", "precedent": {"binding_id": b["id"], "database": b["database"],
                                                          "product": "zeppelin one"}}}
        conn.execute("UPDATE task SET state = 'interrupted', chat_id = 'old', plan = ?, product_id = ? WHERE id = ?",
                     (json.dumps(plan), other, task))
    _import(client, pid, source=source, marked={**MARKED, "Name": {"field": "name"}})
    with store.reading() as conn:
        assert conn.execute("SELECT chat_id FROM task WHERE id = ?", (task,)).fetchone()[0] is None
    assert precedents.start_of(task)["precedent"]["product"] == "A-1"


@pytest.mark.parametrize("named", [True, False])
def test_an_unread_quantity_drops_the_private_cell_it_quotes(named):
    columns = {"Name": {"field": "name"}, "Amount": {"field": "volume", "unit_column": "Note"}, "Note": {"field": "extra"}}
    row = normalize({"Name": "Soap", "Amount": 250, "Note": "zeppelin"}, frozenset(), columns)
    assert "zeppelin" in json.dumps(row.provenance)
    if not named:  # as an import wrote it before it named the column
        for entry in row.provenance.values():
            entry.pop("unit_column", None)
    assert "zeppelin" not in json.dumps(confidential._cleared(row.fields, row.provenance, {"Note"}, "A-1"))


def test_a_key_made_of_the_column_before_the_list_got_another_key_becomes_neutral(client, project):
    pid = portfolio(client)
    named = {"Buyer note": {"field": "name"}, "Name": {"field": "extra"}}
    _, done = _import(client, pid, marked=named, key=["name"])
    _import(client, pid, source=done["source_id"], marked=named, key=["article_no"])
    _import(client, pid, source=done["source_id"], marked={**MARKED, "Name": {"field": "name"}}, key=["article_no"])
    keys = [p["key"] for p in products(client, pid)]
    assert {"A-1", "A-2", "A-3"} < set(keys) and sum(k.startswith("product ") for k in keys) == 3
    _assert_unseen(client, pid)


def test_an_old_key_nothing_visible_explains_becomes_neutral(client, project):
    header = [*HEADER, "Amount"]
    rows = [[*r[:6], f"{n}7 l", 1] for n, r in enumerate(ROWS, 1)]
    was = {"Buyer note": {"field": "content"}, "Amount": {"field": "volume", "unit": "l"},
           "Volume (ml)": {"field": "ignore"}, "Umsatz (EUR)": {"field": "ignore"}, "Units sold": {"field": "ignore"}}
    pid = portfolio(client)
    _, done = _import(client, pid, rows, marked=was, header=header, key=["name", "content"])
    assert "17 l" in json.dumps([p["key"] for p in products(client, pid)])
    _import(client, pid, rows, done["source_id"], was, header, key=["article_no"])
    now = {**was, "Buyer note": {"field": "private"}}
    _import(client, pid, rows, done["source_id"], now, header, key=["article_no"])
    keys = [p["key"] for p in products(client, pid)]
    assert "7 l" not in json.dumps(keys) and {"A-1", "A-2", "A-3"} < set(keys)


def test_an_old_key_gives_way_where_the_content_cell_identifies_the_products_now(client, project):
    header = [*HEADER, "Size"]
    rows = [[*r, f"{n}00 ml"] for n, r in enumerate(ROWS, 1)]
    was = {"Size": {"field": "content"}, "Umsatz (EUR)": {"field": "ignore"}, "Units sold": {"field": "ignore"}}
    pid = portfolio(client)
    _, done = _import(client, pid, rows, marked=was, header=header, key=["extra.Buyer note"])
    _import(client, pid, rows, done["source_id"], was, header, key=["content"])
    now = {**MARKED, "Size": {"field": "content"}}
    before = {p["key"] for p in products(client, pid)}
    preview, _ = _import(client, pid, rows, done["source_id"], now, header, key=["content"])
    keys = {p["key"] for p in products(client, pid)}
    assert "zeppelin" in str(before) and "zeppelin" not in str(keys) and len(keys) == 6
    assert preview["stats"]["new"] == 0 and {k for k in before if "zeppelin" not in k} < keys  # those stay findable
    _assert_unseen(client, pid)


@pytest.mark.parametrize("left_out_between", [False, True])
def test_a_column_is_not_made_private_while_a_worker_builds_with_it(client, project, left_out_between):
    pid, by_name, source = _set_up(client, marked={}, pilots_per_family=0)
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    with store.writing() as conn:
        conn.execute("UPDATE task SET state = 'running' WHERE product_id = ?", (by_name["Shampoo Kids"],))
    if left_out_between:  # the products that delivery lacks keep the column
        _import(client, pid, [r[:6] for r in ROWS[:1]], source, {}, HEADER[:6])
    uid = upload(client, pid, xlsx(ROWS, HEADER))
    mapping = mapping_for(client, pid, uid, source)
    mapping["columns"].update(MARKED)
    body = {"upload_id": uid, "source_id": source, "mapping": mapping}
    r = client.post(f"{API}/portfolios/{pid}/import", json=body, headers=H)
    assert r.status_code == 409 and "Buyer note" in r.text and "zeppelin" in _seen_by_models(client, pid)
    with store.writing() as conn:
        conn.execute("UPDATE task SET state = 'interrupted'")
    _ok(client.post(f"{API}/portfolios/{pid}/import", json=body, headers=H))
    _assert_unseen(client, pid)


def test_a_protected_column_stays_protected_when_a_delivery_lacks_it(client, project):
    pid, by_name, source = _set_up(client)
    preview, _ = _import(client, pid, [r[:4] for r in ROWS], source, {}, HEADER[:4])
    assert preview["stats"]["unchanged"] == 3
    assert _product(client, pid, by_name["Shampoo Mild"])["confidential"]["revenue"]["value"] == 918273  # the last known
    columns = inspect(client, pid, upload(client, pid, xlsx(ROWS, HEADER)), source)["suggestion"]["columns"]
    assert {k: columns[k]["field"] for k in MARKED} == {k: v["field"] for k, v in MARKED.items()}


def test_a_column_that_identifies_the_products_cannot_be_marked(client, project):
    pid = portfolio(client)
    uid = upload(client, pid, xlsx(ROWS, HEADER))
    mapping = mapping_for(client, pid, uid, key=["extra.Buyer note"])
    done = _ok(client.post(f"{API}/portfolios/{pid}/import", json={"upload_id": uid, "mapping": mapping}, headers=H))
    refused = _import(client, pid, source=done["source_id"], expect=400, key=["article_no"])
    assert "identifies the products" in json.dumps(refused)


# -- importing the figures -------------------------------------------------------------------------------------
def test_new_figures_alone_change_no_product(client, project):
    pid, by_name, source = _set_up(client, pilots_per_family=0)
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    rows = [[*r[:4], r[4] + 1, r[5], r[6]] for r in ROWS]
    rows[1][4] = None  # unknown now, never zero
    preview, done = _import(client, pid, rows, source)
    assert (preview["stats"]["changed"], preview["stats"]["sales"]) == (0, 3) and preview["withdrawn"] == []
    assert "stale" not in _states(pid) and "outdated" not in done
    assert "revenue" not in _product(client, pid, by_name["Shampoo Kids"])["confidential"]
    assert _product(client, pid, by_name["Shampoo Mild"])["revisions"] == 1


def test_a_column_given_back_to_the_ai_leaves_the_private_store(client, project):
    pid, by_name, source = _set_up(client)
    _import(client, pid, source=source, marked={"Buyer note": {"field": "extra"}, "Units sold": {"field": "ignore"}})
    p = _product(client, pid, by_name["Shampoo Mild"])
    assert p["fields"]["extra"] == {"Buyer note": "zeppelin one"}
    assert p["confidential"] == {"revenue": {"value": 918273.0, "unit": "EUR"}, "columns": {}}


@pytest.mark.parametrize(("cell", "read"), [
    ("€ 1.234,50", ("1.234,50", "€")), ("-12 EUR", ("-12", "EUR")), ("EUR 12", ("12", "EUR")), ("500 Stück", ("500", "Stück")),
    ("1 000", ("1 000", None)), ("n/a", None), ("Shampoo 250", None), ("12-34", None)])
def test_a_figure_is_read_with_its_currency(cell, read):
    assert figure_text(cell) == read


def test_figures_are_told_by_their_values_and_named_by_our_own_words_only(client, project):
    pid = portfolio(client)
    out = inspect(client, pid, upload(client, pid, xlsx([[*r[:4], f"{r[4]} EUR", *r[5:]] for r in ROWS], HEADER)))
    assert {c["key"] for c in out["columns"] if c["figures"]} == {"Volume (ml)", "Umsatz (EUR)", "Units sold"}
    fields = {k: v["field"] for k, v in out["suggestion"]["columns"].items()}
    assert fields["Units sold"] == "units_sold" and fields["Umsatz (EUR)"] == "extra"


def test_a_figure_that_reads_two_ways_waits_for_the_number_format(client, project):
    pid = portfolio(client)
    refused = _import(client, pid, [[*r[:5], "1.234", r[6]] for r in ROWS], expect=400)
    assert "number format is not clear" in json.dumps(refused)


# -- the first pilot -------------------------------------------------------------------------------------------
def _member(pid, size, complete=2):
    fields = {f: f"{f} of {pid}" for f in ("ingredients", "materials", "packaging")[:complete]}
    return {"id": pid, "family": "Soap", "fields": {**fields, "volume": {"value": size, "unit": "l"}}}


def _first(monkeypatch, members, sales, **profile):
    monkeypatch.setattr(pilots, "released_families", lambda *a: set())
    monkeypatch.setattr(confidential, "sales", lambda *a: {
        k: {f: {"value": v, "unit": u} for f, v, u in figures} for k, figures in sales.items()})
    roles = pilots.plan_roles(object(), "pf", members, {"pilots_per_family": 1, **profile})
    return next((k, v["reason"]) for k, v in roles.items() if v["role"] == "pilot")


SOAPS = [_member("a", 0.5, 3), _member("b", 0.5), _member("c", 0.55), _member("thin", 0.5, 1), _member("refill", 2.0, 3)]


def test_the_best_seller_of_typical_size_with_nearly_complete_data_is_the_first_pilot(monkeypatch):
    sales = {k: [("units", v, None)] for k, v in {"a": 1, "c": 50, "thin": 900, "refill": 999}.items()}
    who, why = _first(monkeypatch, SOAPS, sales)
    assert who == "c" and "best-selling" in why and "units sold" in why and "50" not in why


def test_a_product_with_two_thirds_of_the_sales_is_the_first_pilot_whatever_its_size(monkeypatch):
    def first(refill, members=SOAPS, **others):
        sales = {"a": 10, "b": 10, "c": 20, "thin": 10, "refill": refill, **others}
        return _first(monkeypatch, members, {k: [("units", v, None)] for k, v in sales.items() if v is not None})

    who, why = first(100)  # exactly two thirds of 150
    assert who == "refill" and "whatever its size" in why and not any(c.isdigit() for c in why)
    assert first(99)[0] == "c"
    assert first(100, thin=None)[0] == "c"  # a share of unknown sales is a guess
    assert first(100, thin=0)[0] == "refill"
    # Among the typical sizes too, where the list's other figure would choose another one: revenues in two currencies.
    mixed = {"a": [("units", 10, None), ("revenue", 100, "EUR")], "b": [("units", 100, None), ("revenue", 10, "EUR")],
             "refill": [("units", 10, None), ("revenue", 1, "CHF")]}
    assert _first(monkeypatch, [_member("a", 0.5), _member("b", 0.5), _member("refill", 2.0)], mixed,
                  best_seller_by="revenue")[0] == "b"
    # Returns make nobody else's share larger.
    assert first(50, thin=-100, a=40, b=40, c=40)[0] == "a"
    # Followers learn from it, so its data have to be nearly complete here too.
    assert first(100, [*SOAPS[:4], _member("refill", 2.0, 1)])[0] == "c"


def test_the_profile_says_which_figure_counts_and_the_other_one_stands_in(monkeypatch):
    sales = {"a": [("units", 9, None), ("revenue", 1, "EUR")], "b": [("units", 1, None), ("revenue", 9, "EUR")]}
    assert _first(monkeypatch, SOAPS, sales)[0] == "a"
    assert _first(monkeypatch, SOAPS, sales, best_seller_by="revenue")[0] == "b"
    assert _first(monkeypatch, SOAPS, {"b": [("revenue", 9, "EUR")]})[0] == "b"


def test_without_a_figure_to_go_by_the_choice_is_as_before(monkeypatch):
    plain = _first(monkeypatch, SOAPS, {})
    assert plain[0] == "a" and "best-selling" not in plain[1]
    assert _first(monkeypatch, SOAPS, {"b": [("units", 0, None)]}) == plain  # nothing sold
    assert _first(monkeypatch, SOAPS, {"b": [("revenue", 9, "EUR")], "c": [("revenue", 8, "CHF")]}) == plain


def test_an_unknown_setting_is_refused_and_a_profile_without_it_means_units(client, project):
    pid = portfolio(client)
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()["body"]
    assert cur["best_seller_by"] == "units" and best_seller.figure_of({}) == "units"
    r = client.post(f"{API}/portfolios/{pid}/profile", json={"body": dict(cur, best_seller_by="price")}, headers=H)
    assert r.status_code == 400


# -- the review sample -----------------------------------------------------------------------------------------
def test_the_best_seller_is_in_the_sample_and_no_runner_up_follows_it(client, project):
    pid, by_name, _ = _set_up(client, pilots_per_family=0)
    _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    sample = {s["name"]: s for s in _queue(client, pid)["groups"]["sample"]}
    assert sample["Shampoo Sport"]["sampled"] == "best_seller"
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'accepted' WHERE product_id = ?", (by_name["Shampoo Sport"],))
    after = {s["name"]: s["sampled"] for s in _queue(client, pid)["groups"]["sample"]}
    assert set(after) == set(sample) - {"Shampoo Sport"} and "best_seller" not in after.values()


def test_a_portfolio_with_figures_can_be_deleted(client, project):
    pid, _, _ = _set_up(client)
    _ok(client.post(f"{API}/portfolios/{pid}/delete", headers=H))
    with store.reading() as conn:
        assert conn.execute("SELECT COUNT(*) FROM confidential_value").fetchone()[0] == 0
