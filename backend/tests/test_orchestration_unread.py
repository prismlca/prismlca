"""Delivered cells the import could not read: their text stays apart from the fields' values, counts for the
content hash and the diff, and its provenance survives when a content cell fills the field all the same."""

from __future__ import annotations

from test_orchestration_import import (
    API,
    H,
    mapping_for,
    portfolio,
    products,
    run_import,
    upload,
    xlsx,
)

from prism_lca.orchestration.normalize import UNREAD, content_hash, diff, normalize

COLUMNS = {"Name": {"field": "name"}, "Volume": {"field": "volume"}, "Content": {"field": "content"},
           "Net mass": {"field": "mass_net"}}


def _norm(values: dict, formulas: frozenset[str] = frozenset()):
    return normalize({"Name": "Still water", **values}, formulas, COLUMNS)


def test_an_unread_cell_keeps_its_text_apart_and_never_as_a_value():
    record = _norm({"Volume": "6 x 1,5 l", "Content": "abc"})
    assert "volume" not in record.fields
    assert record.fields[UNREAD] == {"volume": "6 x 1,5 l", "content": "abc"}
    assert record.provenance["volume"]["missing"] is True
    assert record.provenance["volume"]["from"] == "6 x 1,5 l"


def test_a_content_cell_fills_the_field_and_the_unread_cell_stays_in_view():
    record = _norm({"Volume": "6 x 1,5 l", "Content": "9 l"})
    assert record.fields["volume"] == {"value": 9, "unit": "l"}
    assert record.provenance["volume"] == {"column": "Content", "from": "9 l"}
    assert record.provenance[f"{UNREAD}.volume"]["from"] == "6 x 1,5 l"
    assert record.fields[UNREAD] == {"volume": "6 x 1,5 l"}


def test_an_empty_cell_or_a_formula_without_a_result_is_no_unread_text():
    empty = _norm({"Volume": None, "Content": "250 ml"})
    assert UNREAD not in empty.fields and f"{UNREAD}.volume" not in empty.provenance

    formula = _norm({"Content": "250 ml"}, frozenset({"Volume", "Net mass"}))
    assert UNREAD not in formula.fields
    assert formula.provenance["mass_net"]["problem"] == "formula without a stored result"
    # The content filled the volume; the formula in the column of its own stays on record.
    assert formula.provenance[f"{UNREAD}.volume"]["problem"] == "formula without a stored result"


def test_unread_text_counts_for_the_hash_and_the_diff_but_spacing_does_not():
    before = _norm({"Volume": "6 x 1,5 l"}).fields
    spaced = _norm({"Volume": " 6 x 1,5   l "}).fields
    after = _norm({"Volume": "6 x 2 l"}).fields
    assert content_hash(spaced) == content_hash(before)
    assert content_hash(after) != content_hash(before)
    assert diff(before, after) == [{"field": "unread.volume", "before": "6 x 1,5 l", "after": "6 x 2 l"}]
    assert diff({"name": "Still water"}, before) == [{"field": "unread.volume", "before": None, "after": "6 x 1,5 l"}]


def test_the_unit_the_mapping_gives_the_column_goes_with_the_unread_text():
    columns = {"Name": {"field": "name"}, "Size": {"field": "volume", "unit": "ml"}}
    in_ml = normalize({"Name": "Juice", "Size": "6 x 250"}, frozenset(), columns)
    assert in_ml.provenance["volume"]["unit"] == "ml"
    assert in_ml.fields[UNREAD] == {"volume": "6 x 250 (column unit ml)"}
    in_l = normalize({"Name": "Juice", "Size": "6 x 250"}, frozenset(), columns | {"Size": {"field": "volume", "unit": "l"}})
    assert content_hash(in_l.fields) != content_hash(in_ml.fields)
    # A cell that was read keeps no unit of its column on record: its value carries one.
    assert "unit" not in normalize({"Name": "Juice", "Size": 250}, frozenset(), columns).provenance["volume"]


def test_a_new_unread_text_is_a_change_on_the_next_delivery(client, project):
    pid = portfolio(client)
    header = ["Article no", "Name", "Volume"]
    rows = [["W-1", "Still water", "6 x 1,5 l"], ["W-2", "Sparkling water", "1,5 l"]]
    m = mapping_for(client, pid, upload(client, pid, xlsx(rows, header)))
    m["columns"]["Volume"] = {"field": "volume"}
    m["key"] = ["article_no"]
    _, done = run_import(client, pid, xlsx(rows, header), mapping=m)

    again, _ = run_import(client, pid, xlsx(rows, header), source_id=done["source_id"], mapping=m)
    assert again["stats"]["unchanged"] == 2

    rows[0][2] = "6 x 2 l"
    preview, _ = run_import(client, pid, xlsx(rows, header), source_id=done["source_id"], mapping=m)
    assert preview["stats"]["changed"] == 1 and preview["stats"]["unchanged"] == 1
    assert preview["changed"][0]["changes"] == [{"field": "unread.volume", "before": "6 x 1,5 l", "after": "6 x 2 l"}]
    water = next(p for p in products(client, pid) if p["key"] == "W-1")
    detail = client.get(f"{API}/portfolios/{pid}/products/{water['id']}", headers=H).json()
    assert detail["provenance"]["volume"]["from"] == "6 x 2 l"
    assert detail["fields"][UNREAD] == {"volume": "6 x 2 l"}

    # The same text in a column the mapping now reads in litres is another statement.
    rows[0][2] = "6 x 2"
    run_import(client, pid, xlsx(rows, header), source_id=done["source_id"], mapping=m)
    m["columns"]["Volume"] = {"field": "volume", "unit": "l"}
    preview, _ = run_import(client, pid, xlsx(rows, header), source_id=done["source_id"], mapping=m)
    assert preview["changed"][0]["changes"] == [
        {"field": "unread.volume", "before": "6 x 2", "after": "6 x 2 (column unit l)"}]
