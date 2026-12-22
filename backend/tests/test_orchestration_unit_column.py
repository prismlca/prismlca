"""The unit in a column of its own: each row read with its own unit, the same product as with the unit in the cell,
proposed only where the file leaves no choice, and refused where the unit column cannot be used."""

from __future__ import annotations

import pytest
from test_orchestration_import import (
    API,
    H,
    inspect,
    mapping_for,
    portfolio,
    products,
    run_import,
    upload,
    xlsx,
)

from prism_lca.errors import PrismError
from prism_lca.orchestration.mapping import validate
from prism_lca.orchestration.normalize import UNREAD, content_hash, normalize

HEADER = ["Artikel", "Name", "Inhalt", "Einheit"]
ROWS = [
    ["A-1", "Shampoo", 250, "ml"],
    ["A-2", "Cream", 100, "g"],
    ["A-3", "Cleaner", 1, "Liter"],
    ["A-4", "Tabs", 20, "Stück"],
    ["A-5", "Powder", 1.5, "kg"],
]


def _norm(number, unit, field="content", formulas=frozenset(), **spec):
    columns = {"Name": {"field": "name"}, "Inhalt": {"field": field, "unit_column": "Einheit", **spec},
               "Einheit": {"field": "extra"}}
    values = {"Name": "Shampoo", "Inhalt": number, "Einheit": unit}
    return normalize({k: v for k, v in values.items() if v is not None and k not in formulas}, formulas, columns)


def _one_cell(text, field="content", **spec):
    return normalize({"Name": "Shampoo", "Inhalt": text}, frozenset(),
                     {"Name": {"field": "name"}, "Inhalt": {"field": field, **spec}})


@pytest.mark.parametrize(("number", "unit", "cell"), [
    (250, "ml", "250 ml"), ("250", "ML", "250 ml"), (250, "MLT", "250 ml"), (0.25, "Liter", "0,25 l"),
    (100, "GRM", "100 g"), (2, "MTK", "2 m²"), (30, "MTR", "30 m"), (20, "Stk.", "20 Stk."), (20, "Wl", "20 Wl"),
    ("250 ml", "Milliliter", "250 ml"), ("250 ml", None, "250 ml"),
])
def test_a_number_and_the_unit_beside_it_are_the_same_product_as_one_cell(number, unit, cell):
    both, one = _norm(number, unit), _one_cell(cell)
    assert not both.warnings
    assert both.fields == one.fields and content_hash(both.fields) == content_hash(one.fields)
    assert both.content == one.content


def test_the_number_is_quoted_with_its_unit_and_names_the_unit_column():
    entry = _norm(250, "MLT").provenance["volume"]
    assert entry == {"column": "Inhalt", "from": "250 ml", "unit_column": "Einheit", "converted": "250 ml → 0.25 l"}


def test_a_trade_code_is_read_only_in_a_unit_column():
    assert _one_cell("250 MLT").fields["count"] == {"value": 250, "unit": "MLT"}


@pytest.mark.parametrize(("number", "unit", "says"), [
    ("250 ml", "g", "names another unit"), ("250 ml", "Stück", "names another unit"), (12, "M", None),
    ("12 M", "m", "names another unit"), (250, None, "no unit in 'Einheit'"), (3, "100 ml", "is not a unit"),
    (20, "Wl2", "is not a unit"), ("6 x 250", "ml", "could not read"),
])
def test_a_row_that_does_not_say_one_thing_is_not_guessed(number, unit, says):
    record = _norm(number, unit)
    if says is None:  # a capital M is no metre: counted, as in one cell
        assert record.fields["count"] == {"value": 12, "unit": "M"}
        return
    assert [says in message for _field, message in record.warnings] == [True]
    assert set(record.fields) == {"name", UNREAD}


def test_a_unit_of_another_kind_than_the_field_is_not_read():
    assert "not of mass" in _norm(250, "ml", "mass_net").warnings[0][1]
    assert "not a count" in _norm(250, "ml", "count").warnings[0][1]


def test_an_uncalculated_unit_is_said():
    record = _norm(250, None, formulas=frozenset({"Einheit"}))
    assert "formula" in record.warnings[0][1] and len(record.warnings) == 1


def test_an_unread_cell_keeps_the_unit_of_its_row_for_the_hash():
    in_ml, in_l = _norm("6 x 250", "ml"), _norm("6 x 250", "l")
    assert in_ml.fields[UNREAD] == {"content": "6 x 250 (column unit ml)"}
    assert content_hash(in_ml.fields) != content_hash(in_l.fields)
    assert content_hash(in_ml.fields) == content_hash(_norm("6 x 250", "MLT").fields)
    assert _norm("250 ml", "g").fields[UNREAD] == {"content": "250 ml (column unit g)"}


def test_one_unit_column_serves_net_and_gross():
    columns = {"Name": {"field": "name"}, "Net": {"field": "mass_net", "unit_column": "UoM"},
               "Gross": {"field": "mass_gross", "unit_column": "UoM"}}
    record = normalize({"Name": "Flour", "Net": 1000, "Gross": 1015, "UoM": "GRM"}, frozenset(), columns)
    assert record.fields == {"name": "Flour", "mass_net": {"value": 1.0, "unit": "kg"},
                             "mass_gross": {"value": 1.015, "unit": "kg"}}


def test_the_number_format_reads_the_bare_number():
    assert _norm("1.000", "ml", number_format="decimal_comma").fields["volume"]["value"] == 1
    assert _norm("1.000", "ml", number_format="decimal_point").fields["volume"]["value"] == 0.001


# -- the proposal ------------------------------------------------------------------------------------
def _suggest(client, header, rows):
    pid = portfolio(client)
    return inspect(client, pid, upload(client, pid, xlsx(rows, header)))["suggestion"]


def test_a_number_beside_the_only_unit_column_is_proposed_with_it(client, project):
    s = _suggest(client, HEADER, ROWS)
    assert s["columns"]["Inhalt"] == {"field": "content", "unit_column": "Einheit"}
    assert s["columns"]["Einheit"] == {"field": "extra"} and s["why"]["Inhalt"] == "data"
    assert "extra.Einheit" not in s["key"]


def test_the_header_names_the_numbers_and_all_of_them_take_the_units(client, project):
    s = _suggest(client, ["SKU", "Name", "Net weight", "Price", "Gross weight", "UoM"],
                 [["A", "Flour", 1000, 1.2, 1015, "GRM"], ["B", "Sugar", 2, 0.9, 2.1, "KGM"], ["C", "Salt", 500, 1, 510, "g"]])
    assert s["columns"]["Net weight"] == {"field": "mass_net", "unit_column": "UoM"}
    assert s["columns"]["Gross weight"] == {"field": "mass_gross", "unit_column": "UoM"}
    assert s["columns"]["Price"] == {"field": "extra"}


@pytest.mark.parametrize(("header", "rows"), [
    # sold by the piece: no measured unit
    (["Artikel", "Name", "Bestand", "Einheit"], [["A", "Soap", 5, "Stück"], ["B", "Cream", 7, "Stück"], ["C", "Gel", 9, "Karton"]]),
    # mostly pieces, a few by weight
    (["Artikel", "Name", "Bestand", "Einheit"],
     [["A", "Soap", 5, "Stück"], ["B", "Cream", 7, "Stück"], ["C", "Apples", 9, "kg"]]),
    # two bare numbers beside the units
    (["Artikel", "Name", "Preis", "Einheit", "Inhalt"], [["A", "Soap", 2.5, "ml", 250], ["B", "Cream", 3, "g", 100]]),
    # the content is not all bare numbers, or not beside the units: the price is no better for it
    (["Artikel", "Name", "Inhalt", "Einheit", "Preis"],
     [["A", "Soap", 250, "ml", 2.5], ["B", "Cream", 100, "g", 3], ["C", "Salt", "500 g", "g", 4]]),
    (["Inhalt", "Name", "Einheit", "Preis"], [[250, "Soap", "ml", 2.5], [100, "Cream", "g", 3]]),
    # two columns of units
    (["Artikel", "Name", "Inhalt", "Einheit", "Preis je"], [["A", "Soap", 250, "ml", "l"], ["B", "Cream", 100, "g", "kg"]]),
    # the number is not beside the units
    (["Artikel", "Regal", "Name", "Einheit"], [["A", 4, "Soap", "ml"], ["B", 5, "Cream", "g"]]),
    # a code with leading zeros is no number
    (["Artikel", "Name", "Code", "Einheit"], [["A", "Soap", "0012", "ml"], ["B", "Cream", "0013", "g"]]),
])
def test_nothing_is_proposed_where_the_file_leaves_a_choice(client, project, header, rows):
    s = _suggest(client, header, rows)
    assert not [c for c in s["columns"].values() if "unit_column" in c]


@pytest.mark.parametrize(("name", "units", "field"), [
    ("Content", ("ml", "l"), "volume"), ("Content", ("g", "kg"), "mass_net"), ("Volume", ("ml", "g"), "content"),
])
def test_the_column_a_header_names_wins_over_a_price_beside_the_units(client, project, name, units, field):
    s = _suggest(client, ["SKU", "Name", name, "Price", "UoM"],
                 [["A", "Soap", 250, 2.5, units[0]], ["B", "Gel", 1, 3.5, units[1]]])
    assert s["columns"][name] == {"field": field, "unit_column": "UoM"}
    assert s["columns"]["Price"] == {"field": "extra"}


@pytest.mark.parametrize(("size", "cells"), [("Füllmenge", ("250 ml", "100 g")), ("Volume (ml)", (250, 100))])
def test_a_price_per_unit_is_no_size_where_another_column_gives_it(client, project, size, cells):
    header = ["SKU", "Name", size, "Grundpreis", "je"]
    rows = [["A", "Soap", cells[0], 11.96, "l"], ["B", "Cream", cells[1], 14.9, "kg"]]
    assert "unit_column" not in str(_suggest(client, header, rows)["columns"])


def test_a_price_beside_new_units_is_no_size_where_the_last_delivery_had_one(client, project):
    pid = portfolio(client)
    first = upload(client, pid, xlsx([["A", "Soap", 250], ["B", "Cream", 100]], ["SKU", "Name", "Inhalt"]))
    m = mapping_for(client, pid, first)
    m["columns"]["Inhalt"] = {"field": "volume", "unit": "ml"}
    _, done = run_import(client, pid, xlsx([["A", "Soap", 250], ["B", "Cream", 100]], ["SKU", "Name", "Inhalt"]), mapping=m)
    later = upload(client, pid, xlsx([["A", "Soap", 250, 2.5, "ml"], ["B", "Cream", 100, 3.5, "g"]],
                                     ["SKU", "Name", "Inhalt", "Preis", "je"]))
    columns = inspect(client, pid, later, done["source_id"])["suggestion"]["columns"]
    assert columns["Inhalt"] == {"field": "volume", "unit": "ml"} and columns["Preis"] == {"field": "extra"}


def test_a_count_named_by_its_header_takes_no_measured_units(client, project):
    s = _suggest(client, ["SKU", "Name", "Pieces", "Einheit"], [["A", "Soap", 2, "ml"], ["B", "Cream", 3, "g"]])
    assert "unit_column" not in s["columns"]["Pieces"]


# -- import and the next delivery ----------------------------------------------------------------------
def test_the_same_list_again_is_unchanged_in_either_form(client, project):
    pid = portfolio(client)
    _, done = run_import(client, pid, xlsx(ROWS, HEADER))
    sizes = {p["key"]: p for p in products(client, pid)}
    assert len(sizes) == 5
    source = done["source_id"]
    respelt = [[a, n, v, {"ml": "MLT", "Liter": "l", "kg": "KG"}.get(u, u)] for a, n, v, u in ROWS]
    preview, _ = run_import(client, pid, xlsx(respelt, HEADER), source_id=source)
    assert preview["stats"]["unchanged"] == 5 and preview["stats"]["warnings"] == 0
    changed = [ROWS[0][:3] + ["l"]] + ROWS[1:]
    preview, _ = run_import(client, pid, xlsx(changed, HEADER), source_id=source)
    assert [c["changes"][0]["field"] for c in preview["changed"]] == ["volume"]


def test_the_preview_names_other_kinds_with_the_unit_of_the_row(client, project):
    pid = portfolio(client)
    rows = [["A-1", "Foil", 3000, "cm"], ["A-2", "Cream", 100, "g"], ["A-3", "Gel", 100, "ml"]]
    preview, _ = run_import(client, pid, xlsx(rows, HEADER))
    assert preview["counted"] == [{"kind": "length", "unit": "cm", "rows": 1, "examples": [{"row": 2, "text": "3000 cm"}]}]


def test_a_unit_column_the_next_file_does_not_have_is_replaced_or_said(client, project):
    pid = portfolio(client)
    _, done = run_import(client, pid, xlsx(ROWS, HEADER))
    source = done["source_id"]

    renamed = upload(client, pid, xlsx(ROWS, HEADER[:3] + ["ME"]))
    s = inspect(client, pid, renamed, source)["suggestion"]
    assert s["columns"]["Inhalt"] == {"field": "content", "unit_column": "ME"}
    assert s["lost_units"] == {"Inhalt": "Einheit"}

    gone = upload(client, pid, xlsx([r[:3] for r in ROWS], HEADER[:3]))
    m = mapping_for(client, pid, gone, source)
    assert m["columns"]["Inhalt"] == {"field": "content"} and m["lost_units"] == {"Inhalt": "Einheit"}

    m["columns"]["Inhalt"] = {"field": "content", "unit_column": "Einheit"}  # the old mapping sent again
    for step in ("preview", "import"):
        r = client.post(f"{API}/portfolios/{pid}/{step}",
                        json={"upload_id": gone, "source_id": source, "mapping": m}, headers=H)
        assert r.status_code == 400 and "no column 'Einheit'" in r.text


# -- the mapping -------------------------------------------------------------------------------------
@pytest.mark.parametrize(("columns", "key", "says"), [
    ({"Inhalt": {"field": "volume", "unit": "ml", "unit_column": "Einheit"}}, "name", "a unit of its own"),
    ({"Inhalt": {"field": "volume", "unit_column": "Inhalt"}}, "name", "cannot hold the units"),
    ({"Inhalt": {"field": "volume", "unit_column": "Einheit"}, "Einheit": {"field": "brand"}}, "name", "mapped to brand"),
    ({"Inhalt": {"field": "volume", "unit_column": "Einheit"}, "Einheit": {"field": "supplier_unit"}}, "name", "supplier_unit"),
    ({"Inhalt": {"field": "volume", "unit_column": "Einheit"}, "Einheit": {"field": "extra"}}, "extra.Einheit", "identify"),
    ({"Inhalt": {"field": "volume", "unit_column": 3}}, "name", "malformed"),
])
def test_a_unit_column_that_cannot_be_one_is_refused(columns, key, says):
    with pytest.raises(PrismError, match=says):
        validate({"columns": {"Name": {"field": "name"}, **columns}, "key": [key]})


def test_only_a_quantity_keeps_a_unit_column():
    clean = validate({"columns": {"Name": {"field": "name", "unit_column": "Einheit"},
                                  "Inhalt": {"field": "content", "unit_column": "Einheit"}}, "key": ["name"]})
    assert clean["columns"] == {"Name": {"field": "name"}, "Inhalt": {"field": "content", "unit_column": "Einheit"}}
