"""Which sign is the decimal one in a quantity column: what a number shows, what a column shows, what the
mapping proposes, and the import that refuses to guess. Every list here is made up."""
from __future__ import annotations

import io

import pytest
from openpyxl import Workbook
from test_orchestration_import import API, H, inspect, portfolio, products, upload, xlsx

from prism_lca.errors import PrismError
from prism_lca.orchestration import number_format
from prism_lca.orchestration.mapping import validate
from prism_lca.orchestration.normalize import decimal_shown, normalize, parse_number, parse_quantity

COMMA, POINT = "decimal_comma", "decimal_point"


@pytest.mark.parametrize(
    ("written", "shows", "alone", "with_comma", "with_point"),
    [
        ("250", None, 250, 250, 250),
        ("1,5", COMMA, 1.5, 1.5, 1.5),
        ("0,500", COMMA, 0.5, 0.5, 0.5),  # a leading 0 never groups thousands
        ("12.50", POINT, 12.5, 12.5, 12.5),
        ("1.000,5", COMMA, 1000.5, 1000.5, 1000.5),
        ("1,000.5", POINT, 1000.5, 1000.5, 1000.5),
        ("1.234.567", COMMA, 1234567, 1234567, 1234567),  # one sign twice can only group thousands
        ("1,234,567", POINT, 1234567, 1234567, 1234567),
        ("1.000", "ambiguous", None, 1000, 1),
        ("12.500", "ambiguous", None, 12500, 12.5),
        ("1,012", "ambiguous", None, 1.012, 1012),
        ("1 000", None, 1000, 1000, 1000),
        ("1 000,5", COMMA, 1000.5, 1000.5, 1000.5),  # a space groups thousands, so the comma is the decimal
        ("1'000.50", POINT, 1000.5, 1000.5, 1000.5),
        # A sign before the number says nothing about its separators
        ("-1,5", COMMA, -1.5, -1.5, -1.5),
        ("-2.500", "ambiguous", None, -2500, -2.5),
        ("-1.234.567", COMMA, -1234567, -1234567, -1234567),
        ("--2", None, None, None, None),
        # Not numbers: a value made up out of badly grouped digits is said, never read
        ("1.0,5", None, None, None, None),
        ("12.34.5", None, None, None, None),
        ("1 5", None, None, None, None),
        ("1'2", None, None, None, None),
        ("12 50", None, None, None, None),
    ],
)
def test_a_number_shows_its_decimal_sign_or_reads_either_way(written, shows, alone, with_comma, with_point):
    assert decimal_shown(written) == shows
    assert parse_number(written)[0] == alone
    assert parse_number(written, COMMA)[0] == with_comma
    assert parse_number(written, POINT)[0] == with_point


def test_the_reasons_name_the_number_as_written():
    assert parse_number("1.000 ")[1] == "'1.000' could be read with a thousands separator or a decimal point"
    assert parse_number("250,000")[1] == "'250,000' could be read with a thousands separator or a decimal comma"
    assert parse_number("1 5")[1] == "'1 5' is not a number"
    # Without the column's number format a cell that reads either way stays empty, never zero
    columns = {"Name": {"field": "name"}, "Weight": {"field": "mass_net"}}
    norm = normalize({"Name": "Cleaner", "Weight": "1.000 g"}, frozenset(), columns)
    assert "mass_net" not in norm.fields
    assert norm.warnings == [("mass_net", "Weight: '1.000' could be read with a thousands separator or a decimal point")]


def test_a_cell_that_shows_its_sign_is_read_by_it_whatever_the_column_says():
    assert parse_quantity("0,5 kg", "mass", None, POINT).value == 0.5
    assert parse_quantity("1.000,5 g", "mass", None, POINT).value == 1.0005
    assert parse_quantity("1.000 g", "mass", None, POINT).value == 0.001
    assert parse_quantity("1.000 g", "mass", None, COMMA).value == 1


def test_a_column_shows_what_all_its_cells_show():
    values = ["250 g", 1000, "1.000 g", "0,5 kg", "2.500 g", "1,25 kg", "x", None] + ["3.000 g"] * 6
    facts = number_format.column_numbers(values)
    assert facts["shows"] == [COMMA]
    assert facts["examples"][COMMA] == ["0,5 kg", "1,25 kg"]
    assert facts["ambiguous"] == 8  # every cell counts, not only the first examples
    assert len(facts["readings"]) == number_format.AMBIGUOUS_EXAMPLES
    assert facts["readings"][0] == {"text": "1.000 g", "unit": "g", COMMA: 1000, POINT: 1}
    both = number_format.column_numbers(["0,5 kg", "0.5 kg", "1.000 g"])
    assert both["shows"] == [COMMA, POINT]
    # A workbook's numbers are numbers: they show nothing and never read two ways
    assert number_format.column_numbers([1000, 1.5, 250]) == {
        "shows": [], "examples": {COMMA: [], POINT: []}, "ambiguous": 0, "readings": []}


def test_a_supplier_values_column_counts_only_cells_that_are_a_number_alone():
    values = ["-2.500", "1.234 kg", "n. a.", "S. 3", "<0.5", 2.5, None]
    facts = number_format.column_numbers(values, "supplier_value")
    assert facts["shows"] == [] and facts["ambiguous"] == 1
    assert facts["readings"] == [{"text": "-2.500", "unit": None, COMMA: -2500, POINT: -2.5}]
    # As a quantity the same cells count as before: a unit may stand beside the number, a sign may not
    assert [r["text"] for r in number_format.column_numbers(values)["readings"]] == ["1.234 kg"]


def test_the_proposal_keeps_an_answer_the_cells_do_not_contradict():
    unclear = number_format.column_numbers(["1.000 g", "250 g"])
    shows_comma = number_format.column_numbers(["1.000 g", "0,5 kg"])
    only_decimals = number_format.column_numbers(["0,5 kg", "250 g"])
    assert number_format.propose(unclear, None) == (None, None)
    assert number_format.propose(shows_comma, None) == (COMMA, "data")
    assert number_format.propose(only_decimals, None) == (None, None)  # nothing reads two ways: nothing to keep
    assert number_format.propose(unclear, POINT) == (POINT, "previous")
    assert number_format.propose(shows_comma, COMMA) == (COMMA, "previous")
    assert number_format.propose(shows_comma, POINT) == (None, "changed")
    assert number_format.propose(number_format.column_numbers(["0,5 kg", "0.5 kg"]), COMMA) == (None, "changed")


def test_the_number_format_in_the_mapping_is_checked_and_kept_only_for_quantities():
    upload_id = "a" * 64
    base = {"columns": {"Name": {"field": "name"}}, "key": ["name"]}

    def column(spec: dict) -> dict:
        return validate({**base, "columns": {**base["columns"], "Col": spec}})["columns"]["Col"]

    assert column({"field": "mass_net", "number_format": COMMA, "number_format_upload": upload_id}) == {
        "field": "mass_net", "number_format": COMMA, "number_format_upload": upload_id}
    assert column({"field": "content", "number_format": POINT}) == {"field": "content", "number_format": POINT}
    assert column({"field": "supplier_value", "number_format": COMMA}) == {"field": "supplier_value", "number_format": COMMA}
    assert column({"field": "supplier_unit", "number_format": COMMA}) == {"field": "supplier_unit"}
    assert column({"field": "brand", "number_format": COMMA}) == {"field": "brand"}
    assert column({"field": "extra", "number_format": COMMA}) == {"field": "extra"}
    assert column({"field": "volume", "number_format_upload": upload_id}) == {"field": "volume"}
    assert column({"field": "volume", "number_format": POINT, "number_format_upload": "../x"}) == {
        "field": "volume", "number_format": POINT}
    with pytest.raises(PrismError) as err:
        column({"field": "volume", "number_format": "german"})
    assert err.value.code == "mapping_invalid" and "'german' is not a number format" in str(err.value)


# -- through the import ---------------------------------------------------------------------------------
def csv_list(rows: list[list[str]], header: tuple[str, ...] = ("SKU", "Name", "Weight")) -> bytes:
    return ("\n".join(";".join(r) for r in [list(header), *rows]) + "\n").encode()


def suggestion(client, pid, uid, source_id=None) -> dict:
    s = inspect(client, pid, uid, source_id)["suggestion"]
    return {"sheet": s["sheet"], "columns": s["columns"], "key": s["key"]}


def post(client, pid, what, uid, mapping, source_id=None):
    return client.post(f"{API}/portfolios/{pid}/{what}", headers=H,
                       json={"upload_id": uid, "source_id": source_id, "mapping": mapping, "label": "List"})


def answer(mapping: dict, label: str, fmt: str, uid: str | None = None) -> dict:
    spec = {**mapping["columns"][label], "number_format": fmt}
    if uid:
        spec["number_format_upload"] = uid
    return {**mapping, "columns": {**mapping["columns"], label: spec}}


def sources(client, pid) -> list[dict]:
    return next(p for p in client.get(f"{API}/portfolios", headers=H).json()["portfolios"] if p["id"] == pid)["sources"]


def mass(client, pid) -> dict:
    return {p["key"]: (p["mass_net"] or {}).get("value") for p in products(client, pid)}


def test_a_column_whose_cells_show_the_sign_is_read_with_it_and_says_why(client, project):
    pid = portfolio(client)
    content = csv_list([["1", "Soap", "0,5 kg"], ["2", "Cleaner", "1.000 g"], ["3", "Spray", "250 g"]])
    uid = upload(client, pid, content, "list.csv")
    info = inspect(client, pid, uid)
    weight = next(c for c in info["columns"] if c["key"] == "Weight")
    assert weight["kind"] == "mass" and weight["numbers"]["shows"] == [COMMA] and weight["numbers"]["ambiguous"] == 1
    assert info["suggestion"]["columns"]["Weight"] == {"field": "mass_net", "number_format": COMMA}
    assert info["suggestion"]["number_why"] == {"Weight": "data"}
    # Read with the column's sign even when the mapping says nothing: the cells settle it
    m = suggestion(client, pid, uid)
    m["columns"]["Weight"].pop("number_format")
    done = post(client, pid, "import", uid, m)
    assert done.status_code == 200, done.text
    assert mass(client, pid) == {"1": 0.5, "2": 1, "3": 0.25}
    detail = client.get(f"{API}/portfolios/{pid}/products/{products(client, pid, q='Cleaner')[0]['id']}", headers=H)
    assert detail.json()["provenance"]["mass_net"]["number_format"] == COMMA


def test_a_column_that_cannot_tell_is_refused_until_the_person_answers(client, project):
    pid = portfolio(client)
    content = csv_list([["1", "Cleaner", "1.000 g"], ["2", "Spray", "250 g"], ["3", "Gel", "2.500 g"]])
    uid = upload(client, pid, content, "list.csv")
    info = inspect(client, pid, uid)
    weight = next(c for c in info["columns"] if c["key"] == "Weight")
    assert weight["kind"] == "mass"  # "1.000 g" is a mass whichever way it reads
    assert "number_format" not in info["suggestion"]["columns"]["Weight"]
    assert info["suggestion"]["number_why"] == {}
    m = suggestion(client, pid, uid)
    for what in ("preview", "import"):
        refused = post(client, pid, what, uid, m)
        assert refused.status_code == 400
        body = refused.json()["error"]
        assert body["code"] == "mapping_invalid"
        assert "in 'Weight', '1.000 g' is 1000 g with a decimal comma and 1 g with a decimal point" in body["message"]
        assert "Choose the number format for 'Weight'" in body["hint"]
    assert products(client, pid) == [] and sources(client, pid) == []  # nothing written
    done = post(client, pid, "import", uid, answer(m, "Weight", POINT))
    assert done.status_code == 200, done.text
    assert mass(client, pid) == {"1": 0.001, "2": 0.25, "3": 0.0025}


def test_a_column_writing_both_ways_needs_an_answer_given_for_this_file(client, project):
    pid = portfolio(client)
    content = csv_list([["1", "Soap", "0,5 kg"], ["2", "Salt", "0.5 kg"], ["3", "Cleaner", "1.000 g"]])
    uid = upload(client, pid, content, "list.csv")
    m = suggestion(client, pid, uid)
    assert "number_format" not in m["columns"]["Weight"]
    refused = post(client, pid, "preview", uid, m)
    assert "'Weight' writes numbers both ways ('0,5 kg' and '0.5 kg')" in refused.json()["error"]["message"]
    # An answer that says nothing about the file it was given for could be an old mapping sent again
    assert post(client, pid, "preview", uid, answer(m, "Weight", COMMA)).status_code == 400
    assert post(client, pid, "preview", uid, answer(m, "Weight", COMMA, "0" * 64)).status_code == 400
    done = post(client, pid, "import", uid, answer(m, "Weight", COMMA, uid))
    assert done.status_code == 200, done.text
    assert mass(client, pid) == {"1": 0.5, "2": 0.5, "3": 1}


def test_an_answer_against_what_the_cells_show_counts_only_when_given_for_this_file(client, project):
    pid = portfolio(client)
    content = csv_list([["1", "Soap", "0.5 kg"], ["2", "Cleaner", "1.000 kg"]])
    uid = upload(client, pid, content, "list.csv")
    m = suggestion(client, pid, uid)
    refused = post(client, pid, "preview", uid, answer(m, "Weight", COMMA))
    assert "the mapping reads 'Weight' with a decimal comma, but the file writes '0.5 kg'" in refused.json()["error"]["message"]
    done = post(client, pid, "import", uid, answer(m, "Weight", COMMA, uid))
    assert done.status_code == 200, done.text
    assert mass(client, pid) == {"1": 0.5, "2": 1000}


def test_the_next_delivery_reads_with_the_last_answer_and_asks_again_when_the_file_writes_the_other_way(
        client, project):
    pid = portfolio(client)
    first = csv_list([["1", "Cleaner", "1.000 g"], ["2", "Spray", "250 g"]])
    uid = upload(client, pid, first, "list.csv")
    done = post(client, pid, "import", uid, answer(suggestion(client, pid, uid), "Weight", COMMA, uid))
    assert done.status_code == 200, done.text
    source = done.json()["source_id"]

    # Nothing in the next delivery says otherwise: the stored answer reads it, as proposed
    second = csv_list([["1", "Cleaner", "1.000 g"], ["2", "Spray", "2.000 g"]])
    uid2 = upload(client, pid, second, "list.csv")
    proposal = inspect(client, pid, uid2, source)["suggestion"]
    assert proposal["columns"]["Weight"] == {"field": "mass_net", "number_format": COMMA}  # the upload is not kept
    assert proposal["number_why"] == {"Weight": "previous"}
    assert post(client, pid, "import", uid2, suggestion(client, pid, uid2, source), source).status_code == 200
    assert mass(client, pid) == {"1": 1, "2": 2}

    # This one writes "0.5 kg": the answer is not reused, not by the proposal and not when sent again unchanged
    third = csv_list([["1", "Cleaner", "1.000 g"], ["2", "Spray", "0.5 kg"]])
    uid3 = upload(client, pid, third, "list.csv")
    proposal = inspect(client, pid, uid3, source)["suggestion"]
    assert "number_format" not in proposal["columns"]["Weight"] and proposal["number_why"] == {"Weight": "changed"}
    stale = answer(suggestion(client, pid, uid3, source), "Weight", COMMA)
    for mapping in (suggestion(client, pid, uid3, source), stale, answer(stale, "Weight", POINT)):
        refused = post(client, pid, "import", uid3, mapping, source)
        assert refused.status_code == 400
        assert "'Weight' was read with a decimal comma last time, but this file writes '0.5 kg'" in \
            refused.json()["error"]["message"]
    done = post(client, pid, "import", uid3, answer(stale, "Weight", POINT, uid3), source)
    assert done.status_code == 200, done.text
    assert mass(client, pid) == {"1": 0.001, "2": 0.5}


def test_a_column_where_nothing_reads_two_ways_never_asks(client, project):
    pid = portfolio(client)
    uid = upload(client, pid, csv_list([["1", "Soap", "0,5 kg"], ["2", "Salt", "0.5 kg"], ["3", "Gel", "250 g"]]),
                 "list.csv")
    m = suggestion(client, pid, uid)
    assert "number_format" not in m["columns"]["Weight"]
    assert post(client, pid, "import", uid, m).status_code == 200
    assert mass(client, pid) == {"1": 0.5, "2": 0.5, "3": 0.25}
    # A workbook's numbers are numbers
    pid2 = portfolio(client, "Second")
    uid2 = upload(client, pid2, xlsx([["1", "Soap", 1000], ["2", "Salt", 1.5]], ["SKU", "Name", "Weight (g)"]))
    m2 = suggestion(client, pid2, uid2)
    assert post(client, pid2, "import", uid2, m2).status_code == 200
    assert mass(client, pid2) == {"1": 1, "2": 0.0015}


def test_a_content_column_reads_its_numbers_by_its_own_format(client, project):
    pid = portfolio(client)
    content = csv_list([["1", "Water", "1.000 ml"], ["2", "Detergent", "20 Wl"], ["3", "Juice", "0,75 l"],
                        ["4", "Rice", "1.000 g"], ["5", "Tabs", "40 Wl"]], ("SKU", "Name", "Content"))
    uid = upload(client, pid, content, "list.csv")
    m = suggestion(client, pid, uid)
    assert m["columns"]["Content"] == {"field": "content", "number_format": COMMA}
    assert post(client, pid, "import", uid, m).status_code == 200
    by_key = {p["key"]: p for p in products(client, pid)}
    assert by_key["1"]["volume"] == {"value": 1, "unit": "l"} and by_key["4"]["mass_net"] == {"value": 1, "unit": "kg"}


def test_an_answer_on_another_sheet_is_not_carried_over(client, project):
    wb = Workbook()
    first = wb.active
    first.title = "Spring"
    second = wb.create_sheet("Autumn")
    for ws, weight in ((first, "1.000 g"), (second, "2.000 g")):
        ws.append(["SKU", "Name", "Weight"])
        ws.append(["1", "Cleaner", weight])
    buf = io.BytesIO()
    wb.save(buf)
    pid = portfolio(client)
    uid = upload(client, pid, buf.getvalue())
    m = suggestion(client, pid, uid)
    assert m["sheet"] == "Spring"
    done = post(client, pid, "import", uid, answer(m, "Weight", COMMA, uid))
    assert done.status_code == 200, done.text
    source = done.json()["source_id"]
    r = client.post(f"{API}/portfolios/{pid}/inspect", headers=H,
                    json={"upload_id": uid, "sheet": "Autumn", "source_id": source})
    proposal = r.json()["suggestion"]
    assert proposal["sheet"] == "Autumn" and "number_format" not in proposal["columns"]["Weight"]
    answered = post(client, pid, "preview", uid, {**answer(m, "Weight", COMMA), "sheet": "Autumn"}, source)
    assert answered.status_code == 200  # an answer sent for a file that shows no sign stands
    unanswered = post(client, pid, "preview", uid, {**m, "sheet": "Autumn"}, source)
    assert unanswered.status_code == 400


def test_a_format_the_cells_settled_is_kept_so_the_next_delivery_can_contradict_it(client, project):
    pid = portfolio(client)
    uid = upload(client, pid, csv_list([["1", "Cleaner", "1.000 g"], ["2", "Soap", "0,5 kg"]]), "list.csv")
    m = suggestion(client, pid, uid)
    m["columns"]["Weight"].pop("number_format")  # a client that sends no format: the cells settle it
    done = post(client, pid, "import", uid, m)
    assert done.status_code == 200, done.text
    source = done.json()["source_id"]
    assert mass(client, pid) == {"1": 1, "2": 0.5}
    uid2 = upload(client, pid, csv_list([["1", "Cleaner", "1.000 g"], ["2", "Soap", "0.5 kg"]]), "list.csv")
    proposal = inspect(client, pid, uid2, source)["suggestion"]
    assert proposal["number_why"] == {"Weight": "changed"}
    refused = post(client, pid, "preview", uid2, suggestion(client, pid, uid2, source), source)
    assert "'Weight' was read with a decimal comma last time" in refused.json()["error"]["message"]
