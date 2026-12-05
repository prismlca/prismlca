"""Importing product lists into a portfolio: stable identity, the diff of a second import, and what the
preview says about rows it cannot take."""
from __future__ import annotations

import base64
import csv
import io

import pytest
from openpyxl import Workbook

H = {"X-Prism-Token": "test-token"}
API = "/api/v1/orchestration"

HEADER = ["Article no", "Name", "Brand", "Category", "Volume (ml)", "Price"]
ROWS = [
    ["A-1", "Shampoo Mild", "Kleen", "Personal care > Hair care", 250, 2.99],
    ["A-2", "Shampoo Kids", "Kleen", "Personal care > Hair care", 500, 3.49],
    ["A-3", "Hand soap", "Kleen", "Personal care > Skin care", 300, 1.99],
]


def xlsx(rows: list[list], header: list[str] = HEADER) -> bytes:
    wb = Workbook()
    ws = wb.active
    ws.append(header)
    for row in rows:
        ws.append(row)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def portfolio(client, name: str = "Drugstore") -> str:
    r = client.post(f"{API}/portfolios", json={"name": name}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()["id"]


def upload(client, pid: str, content: bytes, name: str = "list.xlsx") -> str:
    r = client.post(f"{API}/portfolios/{pid}/uploads",
                    json={"file": name, "data_b64": base64.b64encode(content).decode()}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()["upload_id"]


def inspect(client, pid: str, uid: str, source_id: str | None = None) -> dict:
    r = client.post(f"{API}/portfolios/{pid}/inspect", json={"upload_id": uid, "source_id": source_id}, headers=H)
    assert r.status_code == 200, r.text
    return r.json()


def mapping_for(client, pid, uid, source_id=None, **changes) -> dict:
    m = inspect(client, pid, uid, source_id)["suggestion"]
    m.pop("why", None)
    m.update(changes)
    return m


def run_import(client, pid, content, source_id=None, mapping=None, name="list.xlsx"):
    uid = upload(client, pid, content, name)
    mapping = mapping or mapping_for(client, pid, uid, source_id)
    body = {"upload_id": uid, "source_id": source_id, "mapping": mapping}
    preview = client.post(f"{API}/portfolios/{pid}/preview", json=body, headers=H)
    assert preview.status_code == 200, preview.text
    done = client.post(f"{API}/portfolios/{pid}/import", json=body, headers=H)
    assert done.status_code == 200, done.text
    return preview.json(), done.json()


def products(client, pid, **params) -> list[dict]:
    r = client.get(f"{API}/portfolios/{pid}/products", params=params, headers=H)
    assert r.status_code == 200, r.text
    return r.json()["products"]


def test_suggestion_reads_header_and_data(client, project):
    pid = portfolio(client)
    uid = upload(client, pid, xlsx(ROWS))
    info = inspect(client, pid, uid)
    cols = info["suggestion"]["columns"]
    assert cols["Article no"] == {"field": "article_no"}
    assert cols["Name"] == {"field": "name"}
    assert cols["Volume (ml)"] == {"field": "volume", "unit": "ml"}
    assert cols["Category"]["field"] == "category"
    assert cols["Price"] == {"field": "extra"}
    assert info["suggestion"]["key"] == ["article_no"]
    assert info["records"] == 3


def test_second_import_of_the_same_list_finds_every_product_unchanged(client, project):
    pid = portfolio(client)
    preview, done = run_import(client, pid, xlsx(ROWS))
    assert preview["stats"]["new"] == 3
    source_id = done["source_id"]
    ids = {p["key"]: p["id"] for p in products(client, pid)}

    # Re-saved with the rows in another order and the columns moved: nothing changed.
    header = ["Name", "Price", "Volume (ml)", "Category", "Brand", "Article no"]
    reordered = [[r[1], r[5], r[4], r[3], r[2], r[0]] for r in reversed(ROWS)]
    preview, done = run_import(client, pid, xlsx(reordered, header), source_id=source_id)
    assert preview["stats"] == {"rows": 3, "new": 0, "changed": 0, "unchanged": 3, "reappeared": 0,
                                "missing": 0, "invalid": 0, "warnings": 0}
    assert {p["key"]: p["id"] for p in products(client, pid)} == ids
    assert all(p["revisions"] == 1 for p in products(client, pid))


def test_spelling_is_not_a_change_but_a_value_is(client, project):
    pid = portfolio(client)
    _, done = run_import(client, pid, xlsx(ROWS))
    rows = [list(r) for r in ROWS]
    rows[0][1] = "  Shampoo   Mild "      # whitespace only
    rows[1][4] = 500.0                     # 500 as a float
    rows[2][4] = 350                       # a real change
    rows[2][5] = 9.99                      # price is an extra field: a change too
    preview, _ = run_import(client, pid, xlsx(rows), source_id=done["source_id"])
    assert preview["stats"]["unchanged"] == 2
    assert preview["stats"]["changed"] == 1
    changes = {c["field"]: c for c in preview["changed"][0]["changes"]}
    assert changes["volume"]["before"] == {"value": 0.3, "unit": "l"}
    assert changes["volume"]["after"] == {"value": 0.35, "unit": "l"}
    assert "extra.Price" in changes


def test_ignored_column_never_makes_a_change(client, project):
    pid = portfolio(client)
    uid = upload(client, pid, xlsx(ROWS))
    m = mapping_for(client, pid, uid)
    m["columns"]["Price"] = {"field": "ignore"}
    _, done = run_import(client, pid, xlsx(ROWS), mapping=m)
    rows = [list(r) for r in ROWS]
    for r in rows:
        r[5] = 0.5
    preview, _ = run_import(client, pid, xlsx(rows), source_id=done["source_id"], mapping=m)
    assert preview["stats"]["unchanged"] == 3


def test_absent_product_is_no_longer_delivered_never_deleted(client, project):
    pid = portfolio(client)
    _, done = run_import(client, pid, xlsx(ROWS))
    preview, _ = run_import(client, pid, xlsx(ROWS[:2]), source_id=done["source_id"])
    assert preview["stats"]["missing"] == 1
    assert preview["missing"][0]["key"] == "A-3"
    listed = {p["key"]: p for p in products(client, pid)}
    assert listed["A-3"]["delivery"] == "missing"
    # It comes back: the same product, delivered again.
    preview, _ = run_import(client, pid, xlsx(ROWS), source_id=done["source_id"])
    assert preview["stats"]["reappeared"] == 1
    again = {p["key"]: p for p in products(client, pid)}
    assert again["A-3"]["id"] == listed["A-3"]["id"]
    assert again["A-3"]["delivery"] == "present"


def test_repeated_and_missing_keys_are_listed_not_imported(client, project):
    pid = portfolio(client)
    rows = ROWS + [["A-1", "Other shampoo", "X", "Hair", 100, 1], [None, "No key", "X", "Hair", 100, 1],
                   ["A-9", None, "X", "Hair", 100, 1]]
    preview, done = run_import(client, pid, xlsx(rows))
    assert preview["stats"]["new"] == 2  # A-2, A-3
    reasons = {(i["row"], tuple(i["reasons"])) for i in preview["invalid"]}
    assert (2, ("the key 'A-1' is in rows 2, 5",)) in reasons
    assert (6, ("the key (article_no) is empty",)) in reasons
    assert (7, ("no product name",)) in reasons
    assert {p["key"] for p in products(client, pid)} == {"A-2", "A-3"}
    assert done["stats"]["invalid"] == 4


def test_quantities_convert_and_ambiguities_are_said(client, project):
    pid = portfolio(client)
    header = ["SKU", "Name", "Weight", "Volume"]
    rows = [
        ["1", "Soap bar", "100 g", None],
        ["2", "Detergent", "1,5 kg", "1.5 l"],
        ["3", "Cleaner", "1.000 g", "6 x 250 ml"],
        ["4", "Spray", "200 ml", None],
    ]
    uid = upload(client, pid, xlsx(rows, header))
    m = mapping_for(client, pid, uid)
    m["columns"]["Weight"] = {"field": "mass_net"}
    m["columns"]["Volume"] = {"field": "volume"}
    m["key"] = ["extra.SKU"] if m["columns"]["SKU"]["field"] == "extra" else ["article_no"]
    preview, _ = run_import(client, pid, xlsx(rows, header), mapping=m)
    by_key = {p["key"]: p for p in products(client, pid)}
    assert by_key["1"]["mass_net"] == {"value": 0.1, "unit": "kg"}
    assert by_key["2"]["mass_net"] == {"value": 1.5, "unit": "kg"}
    assert by_key["2"]["volume"] == {"value": 1.5, "unit": "l"}
    assert by_key["3"]["mass_net"] is None  # never zero
    messages = " ".join(w["message"] for w in preview["warnings"])
    assert "thousands separator" in messages
    assert "6 x 250 ml" in messages
    assert "unit of volume, not of mass" in messages


def test_formula_without_stored_value_is_reported_not_read_as_empty(client, project):
    wb = Workbook()
    ws = wb.active
    ws.append(["Article no", "Name", "Volume (ml)"])
    ws.append(["A-1", "Shampoo", "=200+50"])  # openpyxl stores no value for it
    buf = io.BytesIO()
    wb.save(buf)
    pid = portfolio(client)
    preview, _ = run_import(client, pid, buf.getvalue())
    assert preview["stats"]["warnings"] == 1
    assert "formula" in preview["warnings"][0]["message"]
    detail = client.get(f"{API}/portfolios/{pid}/products/{products(client, pid)[0]['id']}", headers=H).json()
    assert detail["provenance"]["volume"]["problem"] == "formula without a stored value"


@pytest.mark.parametrize(
    ("encoding", "sep"),
    [("utf-8-sig", ";"), ("utf-8", ","), ("cp1252", ";"), ("utf-8", "\t")],
)
def test_csv_variants(client, project, encoding, sep):
    out = io.StringIO()
    writer = csv.writer(out, delimiter=sep)  # quotes "0,5 l" where the comma separates
    writer.writerows([["Artikelnummer", "Name", "Größe"], ["10", "Seife für Hände", "250 ml"],
                      ["11", "Spülmittel", "0,5 l"]])
    content = out.getvalue().encode(encoding)
    pid = portfolio(client)
    uid = upload(client, pid, content, "liste.csv")
    info = inspect(client, pid, uid)
    assert [c["key"] for c in info["columns"]] == ["Artikelnummer", "Name", "Größe"]
    m = info["suggestion"]
    m.pop("why")
    assert m["columns"]["Größe"]["field"] == "volume"  # from the data, not the German header
    m["columns"]["Artikelnummer"] = {"field": "article_no"}
    m["key"] = ["article_no"]
    run_import(client, pid, content, mapping=m, name="liste.csv")
    names = {p["key"]: p["name"] for p in products(client, pid)}
    assert names == {"10": "Seife für Hände", "11": "Spülmittel"}


def test_the_same_list_as_csv_after_a_workbook_is_unchanged(client, project):
    pid = portfolio(client)
    _, done = run_import(client, pid, xlsx(ROWS))
    out = io.StringIO()
    csv.writer(out, delimiter=";").writerows([HEADER, *ROWS])
    content = out.getvalue().encode("utf-8")
    uid = upload(client, pid, content, "list.csv")
    body = {"upload_id": uid, "source_id": done["source_id"],
            "mapping": mapping_for(client, pid, uid, done["source_id"])}
    preview = client.post(f"{API}/portfolios/{pid}/preview", json=body, headers=H).json()
    # The price came from numeric cells first and from text now; it is the same price.
    assert preview["stats"]["unchanged"] == 3 and preview["stats"]["changed"] == 0


def test_composite_keys_never_collide():
    from prism_lca.orchestration.normalize import external_key

    both = ["name", "brand"]
    assert external_key({"name": "A | B", "brand": "C"}, both) != external_key({"name": "A", "brand": "B | C"}, both)
    assert external_key({"name": "A\\", "brand": "|B"}, both) != external_key({"name": "A\\|", "brand": "B"}, both)
    # One part stays as it is: the article number a person searches for.
    assert external_key({"article_no": "A | 1"}, ["article_no"]) == "A | 1"

    def sized(value: float) -> dict:
        return {"name": "Shampoo", "volume": {"value": value, "unit": "l"}}

    sizes = ["name", "volume"]
    assert external_key(sized(0.25), sizes) == "Shampoo | 0.25 l"
    assert external_key(sized(0.2500001), sizes) != external_key(sized(0.25), sizes)


def test_tree_follows_categories_and_keeps_a_renamed_node(client, project):
    pid = portfolio(client)
    _, done = run_import(client, pid, xlsx(ROWS))
    nodes = client.get(f"{API}/portfolios/{pid}/tree", headers=H).json()["nodes"]
    by_name = {n["name"]: n for n in nodes}
    assert by_name["Hair care"]["parent_id"] == by_name["Personal care"]["id"]
    assert by_name["Hair care"]["products"] == 2
    r = client.post(f"{API}/portfolios/{pid}/tree",
                    json={"action": "rename", "node_id": by_name["Hair care"]["id"], "name": "Hair"}, headers=H)
    assert r.status_code == 200, r.text
    rows = ROWS + [["A-4", "Conditioner", "Kleen", "Personal care > Hair care", 200, 3.0]]
    run_import(client, pid, xlsx(rows), source_id=done["source_id"])
    nodes = client.get(f"{API}/portfolios/{pid}/tree", headers=H).json()["nodes"]
    hair = [n for n in nodes if n["id"] == by_name["Hair care"]["id"]][0]
    assert hair["name"] == "Hair" and hair["products"] == 3
    assert not any(n["name"] == "Hair care" for n in nodes)


def test_product_moved_by_hand_stays_put_when_its_category_changes(client, project):
    pid = portfolio(client)
    _, done = run_import(client, pid, xlsx(ROWS))
    node = client.post(f"{API}/portfolios/{pid}/tree", json={"action": "create", "name": "Mine"}, headers=H).json()
    soap = [p for p in products(client, pid) if p["key"] == "A-3"][0]
    client.post(f"{API}/portfolios/{pid}/products/move", json={"product_ids": [soap["id"]], "node_id": node["id"]},
                headers=H)
    rows = [list(r) for r in ROWS]
    rows[2][3] = "Household"
    run_import(client, pid, xlsx(rows), source_id=done["source_id"])
    soap = [p for p in products(client, pid) if p["key"] == "A-3"][0]
    assert soap["node_id"] == node["id"]
    assert len(products(client, pid, node=node["id"])) == 1


def test_product_detail_has_revision_history(client, project):
    pid = portfolio(client)
    _, done = run_import(client, pid, xlsx(ROWS))
    rows = [list(r) for r in ROWS]
    rows[0][2] = "Kleen Pro"
    run_import(client, pid, xlsx(rows), source_id=done["source_id"])
    pid0 = [p for p in products(client, pid) if p["key"] == "A-1"][0]["id"]
    detail = client.get(f"{API}/portfolios/{pid}/products/{pid0}", headers=H).json()
    assert detail["revisions"] == 2
    assert detail["history"][0]["changes"] == [{"field": "brand", "before": "Kleen", "after": "Kleen Pro"}]
    assert detail["provenance"]["volume"]["converted"] == "250 ml → 0.25 l"


def test_mapping_must_name_a_product_name_and_a_key(client, project):
    pid = portfolio(client)
    uid = upload(client, pid, xlsx(ROWS))
    m = mapping_for(client, pid, uid)
    m["columns"]["Name"] = {"field": "extra"}
    r = client.post(f"{API}/portfolios/{pid}/preview", json={"upload_id": uid, "mapping": m}, headers=H)
    assert r.status_code == 400
    assert "product name" in r.json()["error"]["message"]
    m = mapping_for(client, pid, uid, key=[])
    r = client.post(f"{API}/portfolios/{pid}/preview", json={"upload_id": uid, "mapping": m}, headers=H)
    assert r.status_code == 400


def test_upload_refuses_what_is_not_a_list(client, project):
    pid = portfolio(client)
    r = client.post(f"{API}/portfolios/{pid}/uploads",
                    json={"file": "x.xlsx", "data_b64": base64.b64encode(b"PK\x03\x04garbage").decode()}, headers=H)
    assert r.status_code >= 400
    r = client.post(f"{API}/portfolios/{pid}/inspect", json={"upload_id": "../../etc/passwd"}, headers=H)
    assert r.status_code == 404


def test_page_and_filters(client, project):
    pid = portfolio(client)
    rows = [[f"K{i:03d}", f"Product {i}", "B", "Cat > Sub" if i % 2 else "Cat > Other", 100 + i, 1] for i in range(30)]
    run_import(client, pid, xlsx(rows))
    r = client.get(f"{API}/portfolios/{pid}/products", params={"limit": 10, "offset": 10, "sort": "key"}, headers=H)
    body = r.json()
    assert body["total"] == 30 and [p["key"] for p in body["products"]][0] == "K010"
    assert len(products(client, pid, q="product 2")) == 11  # 2, 20–29
    nodes = {n["name"]: n["id"] for n in client.get(f"{API}/portfolios/{pid}/tree", headers=H).json()["nodes"]}
    assert len(products(client, pid, node=nodes["Cat"])) == 30
    assert len(products(client, pid, node=nodes["Sub"])) == 15
