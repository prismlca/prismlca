"""Importing product lists into a portfolio: stable identity, the diff of a second import, and what the
preview says about rows it cannot take."""
from __future__ import annotations

import base64
import csv
import io

import pytest
from openpyxl import Workbook

from prism_lca.errors import PrismError
from prism_lca.orchestration import mapping as mapping_module
from prism_lca.orchestration.normalize import external_key, normalize, parse_content, parse_quantity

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
                                "missing": 0, "invalid": 0, "warnings": 0, "supplier": 0, "sales": 0, "photos": None}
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
    # "1,5 kg" shows the column's decimal comma, so "1.000 g" is a thousand grams (test_orchestration_number_format)
    assert by_key["3"]["mass_net"] == {"value": 1, "unit": "kg"}
    assert by_key["3"]["volume"] is None  # never zero
    messages = " ".join(w["message"] for w in preview["warnings"])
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
    assert detail["provenance"]["volume"]["problem"] == "formula without a stored result"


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


# -- category paths written leaf first ----------------------------------------------------------------
PATH_HEADER = ["Article no", "Name", "Category"]
#: A shop export that writes the category before its parent, one product's path a level deeper than the rest.
LEAF_FIRST_ROWS = [
    ["B-1", "Shampoo Mild", "Shampoo > Hair care"],
    ["B-2", "Shampoo Kids", "Shampoo > Hair care"],
    ["B-3", "Conditioner Repair", "Conditioner > Shampoo > Hair care"],
    ["B-4", "Hair soap", "Hair soap > Hair care"],
    ["B-5", "Liquid soap", "Liquid soap > Soap"],
    ["B-6", "Bar soap", "Bar soap > Soap"],
    ["B-7", "Toothpaste", "Toothpaste > Oral care"],
    ["B-8", "Shower gel", "Shower gel > Body wash"],
]


def _edges(client, pid) -> list[tuple[str, str | None]]:
    """(node name, parent name) for every node, a name appearing once per place in the tree."""
    nodes = client.get(f"{API}/portfolios/{pid}/tree", headers=H).json()["nodes"]
    names = {n["id"]: n["name"] for n in nodes}
    return [(n["name"], names.get(n["parent_id"])) for n in nodes]


def _tree(client, pid) -> dict[str, str | None]:
    """Each node's name → its parent's name, for a tree in which every name appears once."""
    edges = _edges(client, pid)
    tree = dict(edges)
    assert len(tree) == len(edges), f"a name appears in several places: {sorted(edges, key=str)}"
    return tree


def test_path_order_reads_the_tree_not_the_words():
    from prism_lca.orchestration.mapping import path_order

    leaf_first = [r[2] for r in LEAF_FIRST_ROWS]
    assert path_order(leaf_first) == "leaf_first"
    root_first = [" > ".join(reversed(v.split(" > "))) for v in leaf_first]
    assert path_order(root_first) == "root_first"
    assert path_order([r[3] for r in ROWS]) == "root_first"
    # Nothing to turn round: no cell holds a path.
    assert path_order(["Shampoo", "Soap", None, ""]) is None
    # Cannot tell: one leaf name under several departments, or every category with one child. Root first stays.
    assert path_order(["Men > Socks", "Women > Socks"]) == "root_first"
    assert path_order(["Men > Socks", "Women > Socks", "Kids > Socks"]) == "root_first"
    assert path_order(["Men > Socks", "Women > Socks", "Kids > Socks", "Men > Shirts"]) == "root_first"
    assert path_order(["Shampoo > Hair care", "Soap > Body care"]) == "root_first"
    # A grid of departments and kinds is no tree either way: root first stays.
    grid = [f"{d} > {k}" for d in ("Men", "Women", "Kids") for k in ("Socks", "Shirts")]
    assert path_order(grid) == "root_first"
    # A repeated row is one pair, not evidence.
    assert path_order(["Shampoo > Hair care"] * 20 + ["Soap > Body care"]) == "root_first"


def test_leaf_first_paths_are_proposed_turned_round_and_build_the_tree_upright(client, project):
    pid = portfolio(client)
    content = xlsx(LEAF_FIRST_ROWS, PATH_HEADER)
    uid = upload(client, pid, content)
    info = inspect(client, pid, uid)
    column = {c["key"]: c for c in info["columns"]}["Category"]
    assert column["path_order"] == "leaf_first" and column["path_example"] == ["Shampoo", "Hair care"]
    assert info["suggestion"]["columns"]["Category"] == {"field": "category", "level": 1, "path_order": "leaf_first"}
    _, done = run_import(client, pid, content)
    tree = _tree(client, pid)
    assert tree["Hair care"] is None and tree["Soap"] is None
    assert tree["Shampoo"] == "Hair care" and tree["Liquid soap"] == "Soap"
    assert tree["Conditioner"] == "Shampoo"
    by_key = {p["key"]: p for p in products(client, pid)}
    assert by_key["B-3"]["category"] == ["Hair care", "Shampoo", "Conditioner"]
    # The next delivery keeps the order as it was confirmed, and finds every product unchanged.
    uid = upload(client, pid, content)
    again = inspect(client, pid, uid, done["source_id"])["suggestion"]
    assert again["columns"]["Category"]["path_order"] == "leaf_first" and again["why"]["Category"] == "previous"
    preview, _ = run_import(client, pid, content, source_id=done["source_id"])
    assert preview["stats"]["unchanged"] == len(LEAF_FIRST_ROWS)


def test_a_confirmed_order_wins_over_the_values_on_the_next_delivery(client, project):
    """A person who kept a leaf-first list root first is not overruled by the next delivery's proposal."""
    pid = portfolio(client)
    content = xlsx(LEAF_FIRST_ROWS, PATH_HEADER)
    uid = upload(client, pid, content)
    mapping = mapping_for(client, pid, uid)
    mapping["columns"]["Category"].pop("path_order")
    _, done = run_import(client, pid, content, mapping=mapping)
    # Read as written, the tree stands upside down: the leaves are its top level, "Hair care" hangs below each.
    edges = _edges(client, pid)
    roots = {name for name, parent in edges if parent is None}
    assert roots == {"Shampoo", "Conditioner", "Hair soap", "Liquid soap", "Bar soap", "Toothpaste", "Shower gel"}
    assert sorted(parent for name, parent in edges if name == "Hair care") == ["Hair soap", "Shampoo", "Shampoo"]
    uid = upload(client, pid, content)
    info = inspect(client, pid, uid, done["source_id"])
    assert info["suggestion"]["columns"]["Category"] == {"field": "category", "level": 1}
    # The column still says what its values read like, for the mapping table to show.
    assert {c["key"]: c["path_order"] for c in info["columns"]}["Category"] == "leaf_first"


def test_root_first_and_single_level_columns_are_left_as_they_are(client, project):
    pid = portfolio(client)
    info = inspect(client, pid, upload(client, pid, xlsx(ROWS)))
    assert info["suggestion"]["columns"]["Category"] == {"field": "category", "level": 1}
    single = [[f"C-{i}", f"Product {i}", kind] for i, kind in enumerate(["Shampoo", "Soap", "Shampoo"])]
    pid = portfolio(client, "Single")
    info = inspect(client, pid, upload(client, pid, xlsx(single, PATH_HEADER)))
    column = {c["key"]: c for c in info["columns"]}["Category"]
    assert column["path_order"] is None and column["path_example"] is None
    assert info["suggestion"]["columns"]["Category"] == {"field": "category", "level": 1}
    run_import(client, pid, xlsx(single, PATH_HEADER))
    assert _tree(client, pid) == {"Shampoo": None, "Soap": None}


def test_path_order_in_the_mapping_is_checked_and_only_kept_where_a_path_is_split():
    from prism_lca.errors import PrismError
    from prism_lca.orchestration.mapping import validate
    from prism_lca.orchestration.normalize import normalize

    base = {"columns": {"Name": {"field": "name"}}, "key": ["name"]}
    one = {**base, "columns": {**base["columns"], "Cat": {"field": "category", "path_order": "leaf_first"}}}
    assert validate(one)["columns"]["Cat"] == {"field": "category", "level": 1, "path_order": "leaf_first"}
    root = {**base, "columns": {**base["columns"], "Cat": {"field": "category", "path_order": "root_first"}}}
    assert validate(root)["columns"]["Cat"] == {"field": "category", "level": 1}
    with pytest.raises(PrismError, match="not a path order"):
        validate({**base, "columns": {**base["columns"], "Cat": {"field": "category", "path_order": "upward"}}})
    two = {**base, "columns": {**base["columns"],
                               "Group": {"field": "category", "level": 1, "path_order": "leaf_first"},
                               "Kind": {"field": "category", "level": 2}}}
    clean = validate(two)["columns"]
    assert "path_order" not in clean["Group"] and "path_order" not in clean["Kind"]
    norm = normalize({"Name": "x", "Group": "Hair care > Shampoo", "Kind": "Mild"}, frozenset(), clean)
    assert norm.fields["category_hints"] == ["Hair care > Shampoo", "Mild"]
    norm = normalize({"Name": "x", "Cat": "A > B > C > D > E > F > G > H"}, frozenset(), validate(one)["columns"])
    assert norm.fields["category_hints"] == ["H", "G", "F", "E", "D", "C"]


def test_a_declared_content_feeds_mass_volume_or_count_by_its_own_unit(client, project):
    pid = portfolio(client)
    header = ["SKU", "Name", "Content", "Net weight", "Price"]
    rows = [
        ["1", "Soap bar", "100 g", "105 g", "1.99 EUR"],
        ["2", "Shampoo", "300 ml", None, "2.49 EUR"],
        ["3", "Detergent gel 20", "20 Wl", None, "4.95 EUR"],
        ["4", "Detergent gel 50", "50 WL", None, "9.95 EUR"],
        ["5", "Toilet paper", "10 St", None, "3.25 EUR"],
        ["6", "Tooth tablets", "125 st", None, "7.95 EUR"],
        ["7", "Mystery", "abc", None, "0.99 EUR"],
    ]
    content = xlsx(rows, header)
    suggestion = inspect(client, pid, upload(client, pid, content))["suggestion"]
    assert suggestion["columns"]["Content"] == {"field": "content"}
    assert suggestion["columns"]["Price"] == {"field": "extra"}  # prices read as counts, but nothing says so
    preview, done = run_import(client, pid, content)
    by_key = {p["key"]: p for p in products(client, pid)}
    assert by_key["1"]["mass_net"] == {"value": 0.105, "unit": "kg"}  # the column that names the net mass wins
    assert by_key["2"]["volume"] == {"value": 0.3, "unit": "l"} and by_key["2"]["count"] is None
    assert by_key["3"]["count"] == {"value": 20, "unit": "Wl"} and by_key["3"]["mass_net"] is None
    assert by_key["6"]["count"] == {"value": 125, "unit": "st"}  # kept as written; compared without case
    assert by_key["7"]["count"] is None and by_key["7"]["volume"] is None
    assert preview["counted"] == [
        {"kind": "count", "unit": "St", "rows": 2,
         "examples": [{"row": 6, "text": "10 St"}, {"row": 7, "text": "125 st"}]},
        {"kind": "count", "unit": "Wl", "rows": 2,
         "examples": [{"row": 4, "text": "20 Wl"}, {"row": 5, "text": "50 WL"}]},
    ]
    messages = [w["message"] for w in preview["warnings"]]
    assert "Content says 100 g, Net weight says 105 g: the value of Net weight is used" in messages
    assert "Content: could not read 'abc' as one quantity" in messages
    again, _ = run_import(client, pid, content, source_id=done["source_id"])
    assert again["stats"]["unchanged"] == 7


def test_a_count_keeps_its_unit_and_a_mass_or_volume_is_never_one():
    assert parse_quantity("20 Wl", "count", None).unit == "Wl"
    assert parse_quantity("3 Stück", "count", None).unit == "Stück"
    assert parse_quantity("20 Stk.", "count", None).unit == "Stk"
    assert parse_quantity(10, "count", "rolls").value == 10 and parse_quantity(10, "count", "rolls").unit == "rolls"
    assert parse_quantity("2 kg", "count", None).problem == "'kg' is a unit of mass, not a count"
    assert parse_quantity("20", "count", None).value is None  # nothing says what is counted
    assert parse_quantity("2 m3", "volume", None).value == 2000 and parse_quantity("2 m³", "volume", None).value == 2000
    assert parse_content("300 ml")[0] == "volume" and parse_content("100 g")[0] == "mass_net"
    assert parse_content("20 Wl")[0] == "count"
    assert parse_content(20)[0] is None and parse_content("6 x 250 ml")[0] is None


def test_a_key_on_the_content_takes_what_the_content_declared():
    columns = {"Name": {"field": "name"}, "Content": {"field": "content"}, "Net mass": {"field": "mass_net"}}

    def key(**values):
        record = normalize({"Name": "Gel", **values}, frozenset(), columns)
        return external_key(record.fields, ["name", "content"], record.content)

    # Two packs of one net mass are told apart by the wash loads they declare, not by the other column.
    assert key(Content="20 Wl", **{"Net mass": "1 kg"}) == "Gel | 20 Wl"
    assert key(Content="50 Wl", **{"Net mass": "1 kg"}) == "Gel | 50 Wl"
    assert key(Content="300 ml") == "Gel | 0.3 l"
    assert key(**{"Net mass": "1 kg"}) is None  # no content declared: no key, whatever else is there


def test_the_proposal_reads_mixed_contents_and_leaves_a_lone_odd_unit_alone():
    kind = mapping_module._quantity_kind
    assert kind(["300 ml", "100 g", "20 Wl", "25 Wl", "500 ml"], None) == "content"
    assert kind(["100 g"] * 5 + ["200 ml"], None) == "content"
    assert kind(["300 ml"] * 9 + ["300 mll"], None) == "volume"  # one misspelt unit is no content
    assert kind(["20 Wl", "50 WL", "25 Wl"], None) == "count"
    assert kind(["S", "M", "L"], None) is None
    # A content takes mixed or counted values; plain masses or volumes go to their own field, which keeps a
    # unit only the header names.
    fits = mapping_module._fits
    assert fits("content", "content") and fits("content", "count")
    assert not fits("content", "volume") and not fits("content", "mass") and not fits("content", None)


def test_a_content_header_over_plain_numbers_keeps_the_headers_unit(client, project):
    pid = portfolio(client)
    content = xlsx([["1", "Shampoo", 300], ["2", "Lotion", 500]], ["SKU", "Name", "Content (ml)"])
    suggestion = inspect(client, pid, upload(client, pid, content))["suggestion"]
    assert suggestion["columns"]["Content (ml)"] == {"field": "volume", "unit": "ml"}


def test_a_count_unit_in_the_mapping_is_checked_and_a_content_takes_none():
    def mapped(spec):
        return mapping_module.validate({"columns": {"Name": {"field": "name"}, "Size": spec},
                                        "key": ["name", spec["field"]]})["columns"]["Size"]

    assert mapped({"field": "count", "unit": " rolls "}) == {"field": "count", "unit": "rolls"}
    assert mapped({"field": "content", "unit": "ml"}) == {"field": "content"}
    with pytest.raises(PrismError, match="unit of mass, not a count"):
        mapped({"field": "count", "unit": "kg"})
