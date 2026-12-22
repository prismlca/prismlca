"""Areas and lengths as kinds of quantity: a product sold by the metre or the square metre (foil, tape, floss, floor
covering) declares its content as a length or an area, kept in m and m², and its results are put per that basis."""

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

from prism_lca.orchestration import (
    filter_fields,
    mapping,
    pilots,
    reference_check,
    references,
    review,
    scoring,
)
from prism_lca.orchestration.connectors.base import Column, SchemaSample, SourceRecord
from prism_lca.orchestration.model_index.filter import parser as p
from prism_lca.orchestration.normalize import (
    SPELLED_UNITS,
    UNITS,
    content_hash,
    external_key,
    normalize,
    parse_content,
    parse_quantity,
    quantity_text,
    unit_kind,
    unit_symbol,
)


# -- reading a cell ------------------------------------------------------------------------------------------
def test_an_area_or_a_length_is_read_in_its_base_unit():
    assert parse_content("30 m") == ("length", parse_content("30 m")[1])
    length = parse_quantity("250 cm", "length", None)
    assert (length.value, length.unit) == (2.5, "m")
    assert parse_quantity("75 Meter", "length", None).value == 75
    area = parse_quantity("2,5 m²", "area", None)
    assert (area.value, area.unit) == (2.5, "m²")
    ascii_area = parse_quantity("2,5 m2", "area", None)
    assert ascii_area.value == 2.5 and ascii_area.unit == "m²"
    assert parse_quantity("12 qm", "area", None).value == 12
    assert parse_quantity("500 cm2", "area", None).value == 0.05


def test_a_digit_after_a_unit_belongs_to_it_only_for_a_measured_unit():
    # "m2" is a square metre; "Wl2" is no unit at all and stays unread rather than becoming a count of "Wl".
    assert unit_kind("m2") == "area" and unit_kind("cm2") == "area"
    assert parse_content("20 Wl")[0] == "count"
    assert quantity_text("20 Wl2") is None
    # A volume in cubic metres reads as before.
    assert parse_quantity("2 m3", "volume", None).value == 2000


def test_the_usual_german_and_english_words_for_a_unit_are_that_unit():
    for text, field, value, unit in (
        ("5 Liter", "volume", 5, "l"), ("1,5 litres", "volume", 1.5, "l"), ("750 Milliliter", "volume", 0.75, "l"),
        ("250 Gramm", "mass_net", 0.25, "kg"), ("2 KILOGRAMM", "mass_net", 2, "kg"), ("500 grams", "mass_net", 0.5, "kg"),
        ("30 Zentimeter", "length", 0.3, "m"), ("12 Quadratmeter", "area", 12, "m²"),
    ):
        target, quantity = parse_content(text)
        assert (target, quantity.value, quantity.unit) == (field, value, unit), text
    # Every word is in the table of its symbol's kind, with the symbol's own factor.
    for symbol, words in SPELLED_UNITS.items():
        kind = unit_kind(symbol)
        for word in words:
            assert unit_kind(word) == kind and UNITS[kind][word] == UNITS[kind][symbol] and unit_symbol(word) == symbol
    # Words that name two amounts, or something else, stay counts.
    assert parse_content("2 Pfund")[0] == parse_content("2 Ton")[0] == "count"


def test_a_spelled_out_unit_gives_the_same_product_as_its_symbol():
    columns = {"Name": {"field": "name"}, "Content": {"field": "content"}}
    a, b = (normalize({"Name": "Soap", "Content": c}, frozenset(), columns) for c in ("5 Liter", "5 l"))
    assert content_hash(a.fields) == content_hash(b.fields)


def test_a_header_with_a_spelled_out_unit_proposes_the_unit_the_mapping_offers():
    sample, records = _sample({"SKU": ["1", "2"], "Name": ["a", "b"], "Net weight (Gramm)": [250, 500]})
    assert mapping.suggest(sample, records)["columns"]["Net weight (Gramm)"] == {"field": "mass_net", "unit": "g"}


def test_a_previous_count_in_litres_becomes_a_volume():
    def carried(cells, spec):
        sample, records = _sample({"Name": [f"P{i}" for i in range(len(cells))], "Size": cells})
        out = mapping.suggest(sample, records, {"columns": {"Name": {"field": "name"}, "Size": spec}, "key": ["name", "count"]})
        mapping.validate({"columns": out["columns"], "key": out["key"]})
        return out["columns"]["Size"], out["key"]

    assert carried([5, 10], {"field": "count", "unit": "Liter"}) == ({"field": "volume", "unit": "l"}, ["name", "volume"])
    assert carried(["5 Liter", "20 Wl"], {"field": "count"}) == ({"field": "content"}, ["name", "content"])


def test_a_model_or_a_supplier_value_per_a_spelled_out_unit_meets_the_product():
    assert references._base_spelling("Liter") == "l" and references._base_spelling("KG") == "kg"
    assert references._base_spelling("Zentimeter") == "Zentimeter"  # per cm is not per m
    assert scoring.per_quantity(1.0, None, {"amount": 250, "unit": "Gramm"}) == (4.0, "kg")


def test_a_count_kept_before_its_unit_was_read_compares_as_the_quantity_it_is():
    known = object.__new__(review._Portfolio)
    known._revisions = {"old": '{"count": {"value": 5, "unit": "Liter"}}',
                        "both": '{"volume": {"value": 2, "unit": "l"}, "count": {"value": 5, "unit": "Liter"}}',
                        "loads": '{"count": {"value": 20, "unit": "Wl"}}'}
    assert known.quantities("old") == {"l": 5}
    assert known.quantities("both") == {"l": 2}
    assert known.quantities("loads") == {"count": {"value": 20, "unit": "Wl"}}


def test_an_area_or_length_is_no_count_and_a_count_column_says_so():
    assert parse_quantity("2 m", "count", None).problem == "'m' is a unit of length, not a count"
    assert parse_quantity("3 m²", "count", None).problem == "'m²' is a unit of area, not a count"
    # Prices and package counts are no length: an M after a number is a metre only as a whole unit.
    assert parse_content("2.99 EUR")[0] == "count"
    assert parse_content("6 x 1,5 l")[0] is None and parse_content("30 m x 30 cm")[0] is None


def test_the_same_cell_gives_the_same_key_and_hash_however_its_unit_is_written():
    columns = {"Name": {"field": "name"}, "Content": {"field": "content"}}

    def record(content):
        return normalize({"Name": "Floss", "Content": content}, frozenset(), columns)

    a, b = record("2,5 m2"), record("2,5 m²")
    assert a.fields["area"] == b.fields["area"] == {"value": 2.5, "unit": "m²"}
    assert content_hash(a.fields) == content_hash(b.fields)
    assert external_key(a.fields, ["name", "content"], a.content) == "Floss | 2.5 m²"
    assert external_key(record("30 m").fields, ["name", "content"], record("30 m").content) == "Floss | 30 m"


# -- the proposal --------------------------------------------------------------------------------------------
def _sample(values: dict[str, list]) -> tuple[SchemaSample, list[SourceRecord]]:
    labels = list(values)
    n = max(len(v) for v in values.values())
    records = [SourceRecord(i + 2, {label: values[label][i] for label in labels if i < len(values[label])})
               for i in range(n)]
    columns = [Column(label, chr(65 + i), [str(v) for v in values[label][:3]]) for i, label in enumerate(labels)]
    return SchemaSample(columns, [], None, n), records


def test_a_column_of_lengths_alone_is_not_proposed_as_a_length():
    # Width, height or thickness of one piece reads the same as a content sold by the metre: only a person tells.
    sample, records = _sample({"SKU": ["1", "2", "3"], "Name": ["a", "b", "c"], "Width": ["30 cm", "45 cm", "60 cm"]})
    out = mapping.suggest(sample, records)
    assert out["columns"]["Width"] == {"field": "extra"} and out["why"]["Width"] == "none"


def test_a_content_column_with_lengths_among_volumes_is_a_content():
    sample, records = _sample({"SKU": ["1", "2", "3", "4"], "Name": ["a", "b", "c", "d"],
                               "Content": ["250 ml", "30 m", "500 ml", "50 m"]})
    out = mapping.suggest(sample, records)
    assert out["columns"]["Content"] == {"field": "content"}


def test_a_previous_count_column_of_lengths_becomes_a_content_and_the_key_follows():
    sample, records = _sample({"SKU": ["1", "2", "3"], "Name": ["Floss", "Foil", "Gel"],
                               "Size": ["30 m", "50 m", "20 Wl"]})
    previous = {"columns": {"SKU": {"field": "extra"}, "Name": {"field": "name"}, "Size": {"field": "count"}},
                "key": ["name", "count"]}
    out = mapping.suggest(sample, records, previous)
    assert out["columns"]["Size"] == {"field": "content"} and out["why"]["Size"] == "kinds"
    assert out["key"] == ["name", "content"] and out["why"]["Name"] == "previous"


def test_a_previous_count_column_with_a_length_unit_becomes_a_length():
    sample, records = _sample({"SKU": ["1", "2"], "Name": ["Foil", "Tape"], "Roll": [30, 50]})
    previous = {"columns": {"Name": {"field": "name"}, "Roll": {"field": "count", "unit": "m"}}, "key": ["name"]}
    out = mapping.suggest(sample, records, previous)
    assert out["columns"]["Roll"] == {"field": "length", "unit": "m"} and out["why"]["Roll"] == "kinds"


def test_a_previous_count_column_moves_only_where_it_keeps_every_cell_it_read():
    def carried(cells, spec):
        sample, records = _sample({"Name": [f"P{i}" for i in range(len(cells))], "Size": cells})
        out = mapping.suggest(sample, records, {"columns": {"Name": {"field": "name"}, "Size": spec}, "key": ["name"]})
        mapping.validate({"columns": out["columns"], "key": out["key"]})  # what the preview checks first
        return out["columns"]["Size"]

    # A count in metres is no mapping any more, and the person said metres: a length, whatever else stands there.
    assert carried([30, "20 Wl"], {"field": "count", "unit": "m"}) == {"field": "length", "unit": "m"}
    # A content would lose the wash loads the column unit gives bare numbers: the column keeps its mapping, even
    # where the content would read more cells.
    assert carried([20, "30 m", "50 m"], {"field": "count", "unit": "Wl"}) == {"field": "count", "unit": "Wl"}
    # Cells with their own units: a content keeps every one of them and reads the lengths too.
    assert carried(["30 m", "20 Wl"], {"field": "count"}) == {"field": "content"}


def test_a_count_in_months_never_meets_a_length_in_metres():
    assert scoring.basis_key("M") != scoring.basis_key("m") and scoring.basis_key("WL") == scoring.basis_key("Wl")
    entry = {"quantities": {"m": 30.0, "count": {"value": 12, "unit": "M"}}}
    assert reference_check._quantity_per(entry, "M") == {"value": 12, "unit": "M", "kind": "count"}
    assert reference_check._quantity_per(entry, "m") == {"value": 30.0, "unit": "m"}
    assert scoring.reference_basis("M") is None
    # A model of one M is a model of the counted unit, not of a metre: per M, never per the product's length.
    count = {"value": 12, "unit": "M", "kind": "count"}
    assert scoring.per_quantity(24.0, count, {"amount": 1, "unit": "M"}) == (24.0, "M")
    built, why = reference_check.per_piece(24.0, {"amount": 1, "unit": "M"}, {"m": 30.0})
    assert built == 24.0 and why == ""


def test_a_model_of_a_kilometre_or_a_hectare_is_put_per_m_or_m2():
    assert scoring.per_quantity(100.0, {"value": 30, "unit": "m"}, {"amount": 1, "unit": "kilometer"}) == (0.1, "m")
    assert scoring.per_quantity(50.0, None, {"amount": 1, "unit": "hectare"}) == (0.005, "m²")
    built, _ = reference_check.per_piece(100.0, {"amount": 1, "unit": "kilometer"}, {"m": 30.0})
    assert abs(built - 3.0) < 1e-9
    # Every spelling the import reads is a reference unit too: a model of 1 cm² is per cm², not a piece.
    for unit in ("cm²", "cm2", "mm²", "qm", "Meter", "metres"):
        assert scoring.reference_basis(unit), unit
    per, basis = scoring.per_quantity(1.0, {"value": 0.01, "unit": "m²"}, {"amount": 1, "unit": "cm²"})
    assert basis == "m²" and abs(per - 1e4) < 1e-6


def test_a_capital_m_alone_is_no_metre():
    # "12 M" after opening is twelve months; the metre's symbol is lower case. Other units read without case.
    assert parse_content("12 M")[0] == "count" and parse_content("12 M")[1].unit == "M"
    assert parse_content("12 m")[0] == "length"
    assert parse_content("30 CM")[1].value == 0.3 and parse_content("2 M2")[0] == "area"
    sample, records = _sample({"Name": ["Cream", "Lotion"], "PAO": ["12 M", "6 M"]})
    previous = {"columns": {"Name": {"field": "name"}, "PAO": {"field": "count"}}, "key": ["name"]}
    out = mapping.suggest(sample, records, previous)
    assert out["columns"]["PAO"] == {"field": "count"} and out["why"]["PAO"] == "previous"


def test_a_content_header_with_a_length_unit_over_plain_numbers_is_a_length():
    sample, records = _sample({"SKU": ["1", "2"], "Name": ["Foil", "Tape"], "Content (m)": [30, 50],
                               "Content (m²)": [None, None]})
    out = mapping.suggest(sample, records)
    assert out["columns"]["Content (m)"] == {"field": "length", "unit": "m"}
    assert out["why"]["Content (m)"] == "header"


def test_a_previous_count_column_of_counts_stays_as_it_was():
    sample, records = _sample({"SKU": ["1", "2"], "Name": ["Gel", "Tabs"], "Loads": ["20 Wl", "40 Wl"]})
    previous = {"columns": {"Name": {"field": "name"}, "Loads": {"field": "count"}}, "key": ["name"]}
    out = mapping.suggest(sample, records, previous)
    assert out["columns"]["Loads"] == {"field": "count"} and out["why"]["Loads"] == "previous"


# -- an import, end to end -----------------------------------------------------------------------------------
def test_an_import_reads_lengths_and_areas_and_lists_them_in_the_preview(client, project):
    pid = portfolio(client)
    header = ["SKU", "Name", "Content"]
    rows = [["1", "Dental floss", "50 m"], ["2", "Cling film", "30 m"], ["3", "Floor tiles", "2,5 m²"],
            ["4", "Shampoo", "250 ml"], ["5", "Gel", "20 Wl"]]
    content = xlsx(rows, header)
    preview, done = run_import(client, pid, content)
    by_key = {row["key"]: row for row in products(client, pid)}
    assert by_key["1"]["length"] == {"value": 50, "unit": "m"} and by_key["1"]["count"] is None
    assert by_key["3"]["area"] == {"value": 2.5, "unit": "m²"}
    assert by_key["4"]["volume"] == {"value": 0.25, "unit": "l"} and by_key["4"]["length"] is None
    assert [(c["kind"], c["unit"], c["rows"]) for c in preview["counted"]] == [
        ("length", "m", 2), ("area", "m²", 1), ("count", "Wl", 1)]
    assert preview["counted"][0]["examples"] == [{"row": 2, "text": "50 m"}, {"row": 3, "text": "30 m"}]
    again, _ = run_import(client, pid, content, source_id=done["source_id"])
    assert again["stats"]["unchanged"] == 5


def test_a_length_column_keeps_the_unit_the_mapping_gives(client, project):
    pid = portfolio(client)
    content = xlsx([["1", "Tape", 25], ["2", "Foil", 3000]], ["SKU", "Name", "Roll length"])
    uid = upload(client, pid, content)
    m = mapping_for(client, pid, uid)
    m["columns"]["Roll length"] = {"field": "length", "unit": "cm"}
    r = client.post(f"{API}/portfolios/{pid}/import", json={"upload_id": uid, "mapping": m}, headers=H)
    assert r.status_code == 200, r.text
    by_key = {row["key"]: row for row in products(client, pid)}
    assert by_key["2"]["length"] == {"value": 30, "unit": "m"}


# -- results per basis ---------------------------------------------------------------------------------------
def test_a_result_is_put_per_m_or_m2_and_never_meets_another_basis():
    per = scoring.per_quantity
    assert per(6.0, {"value": 30, "unit": "m"}, {"amount": 1, "unit": "unit"}) == (0.2, "m")
    assert per(5.0, {"value": 2.5, "unit": "m²"}, {"amount": 1, "unit": "unit"}) == (2.0, "m²")
    # A model of one square metre is already per m², whatever the product data give.
    assert per(4.0, None, {"amount": 1, "unit": "square meter"}) == (4.0, "m²")
    assert per(4.0, None, {"amount": 2, "unit": "meter"}) == (2.0, "m")


def test_a_model_of_one_metre_is_scaled_to_the_piece_by_its_length():
    built, why = reference_check.per_piece(0.2, {"amount": 1, "unit": "meter"}, {"m": 30.0})
    assert built == 6.0 and why == ""
    missing, why = reference_check.per_piece(0.2, {"amount": 1, "unit": "meter"}, {"kg": 0.1})
    assert missing is None and "no length" in why


def test_m_names_an_area_or_length_and_does_not_count_it_as_mass_or_volume():
    line = scoring.quantity_points(False, False, None, {"value": 30, "unit": "m"})
    assert line["points"] == 15
    assert "only as a length (30 m), no mass or volume" in line["detail"]
    assert scoring.quantity_points(True, False, None, {"value": 30, "unit": "m"}) is None


def test_a_supplier_value_per_m2_written_otherwise_meets_the_area_basis():
    base = {"value": 1.2, "unit": "kg CO2-Eq", "method": ["IPCC", "GWP100"]}
    assert references.clean_supplier(base | {"per": "m2"})["per"] == "m²"
    assert references.clean_supplier(base | {"per": "qm"})["per"] == "m²"
    assert references.clean_supplier(base | {"per": "Meter"})["per"] == "m"
    assert references.clean_supplier(base | {"per": "cm"})["per"] == "cm"  # per cm is not per m
    assert references.quantity_of({"length": {"value": 30, "unit": "m"}}) == ("m", 30)
    assert references.quantity_of({"volume": {"value": 0.25, "unit": "l"},
                                   "length": {"value": 30, "unit": "m"}}) == ("l", 0.25)


def test_pilots_compare_lengths_with_lengths():
    assert pilots.size_of({"length": {"value": 30, "unit": "m"}}) == ("length", 30.0)
    assert pilots.size_of({"area": {"value": 2.5, "unit": "m²"}}) == ("area", 2.5)
    assert pilots.size_of({"mass_gross": {"value": 0.2, "unit": "kg"}}) == ("mass", 0.2)


# -- the filter language -------------------------------------------------------------------------------------
def test_a_filter_takes_lengths_and_areas_in_their_units():
    assert p.UNITS["km"] == ("length", 1000.0) and p.UNITS["cm"] == ("length", 0.01)
    assert p.UNITS["m2"] == ("area", 1.0)
    fields = filter_fields.product_context("P").fields
    assert "product.area" in fields and "product.length" in fields
