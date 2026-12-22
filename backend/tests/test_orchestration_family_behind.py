"""A delivery that changes a product's name or category keeps its family and says so (orchestration/family_behind.py):
in the import preview, on the Products tab, at its outdated model and at the work order that would update it — until
a person settles the family, and without changing or holding back anything."""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H, products, run_import, xlsx
from test_orchestration_work_orders import _SOURCES, HEADER, ROWS, _ok, _setup

from prism_lca.engine import reservation
from prism_lca.orchestration import store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _deliver(client, pid: str, **cells: dict[int, object]) -> tuple[dict, dict]:
    """The next delivery with these cells changed, by article number ("A_1" for A-1) and column."""
    rows = [r[:] for r in ROWS]
    for row in rows:
        for column, value in cells.get(row[0].replace("-", "_"), {}).items():
            row[column] = value
    return run_import(client, pid, xlsx(rows, HEADER), source_id=_SOURCES[pid])


def _behind(client, pid: str) -> list[str]:
    listed = [p["key"] for p in products(client, pid, family_behind=True)]
    (portfolio,) = [p for p in _ok(client.get(f"{API}/portfolios", headers=H))["portfolios"] if p["id"] == pid]
    assert portfolio["family_behind"] == len(listed)
    marked = [p["key"] for p in products(client, pid) if p["family_since"]]
    assert sorted(marked) == sorted(listed)
    return sorted(listed)


def _order(client, order_id: str) -> dict:
    return _ok(client.get(f"{API}/work-orders/{order_id}", headers=H))


CONDITIONER = {1: "Conditioner Mild", 3: "Personal care > Conditioner"}


def test_a_new_name_or_category_keeps_the_family_and_is_shown_everywhere(client, token, project):
    pid, _ids = _setup(client, token)
    with store.writing() as conn:  # published, as the review queue lists models
        conn.execute("UPDATE binding SET signals = '{}'")
    # A-1 has a model, A-4 has none; A-2 changes in its volume alone.
    preview, done = _deliver(client, pid, A_1=CONDITIONER, A_2={4: 600}, A_4={1: "Conditioner New"})
    assert preview["kept_families"] == 2
    assert {c["key"]: c["kept_family"] for c in preview["changed"]} == {"A-1": "Shampoo", "A-2": None, "A-4": "Shampoo"}
    assert _behind(client, pid) == ["A-1", "A-4"]
    a1 = next(p for p in products(client, pid) if p["key"] == "A-1")
    assert (a1["family"], a1["classification"]) == ("Shampoo", "confirmed")
    assert a1["family_since"] == {"name": "Shampoo Mild", "category": ["Personal care", "Hair care"]}
    one = _ok(client.get(f"{API}/portfolios/{pid}/products/{a1['id']}", headers=H))
    assert one["family_since"] == a1["family_since"]
    queue = _ok(client.get(f"{API}/portfolios/{pid}/review", params={"group": "stale"}, headers=H))
    stale = {i["key"]: i["family_behind"] for i in queue["groups"]["stale"]}
    assert stale == {"A-1": True, "A-2": False}
    # The order is for products with a model: A-4 is not among them.
    assert _order(client, done["work_order_id"])["family_behind"] == 1


def test_later_deliveries_neither_hide_it_nor_invent_it(client, token, project):
    pid, _ids = _setup(client, token)
    _, done = _deliver(client, pid, A_1={4: 300})
    assert _behind(client, pid) == [] and _order(client, done["work_order_id"])["family_behind"] == 0
    # The model is outdated already and its order waits: the second delivery still shows.
    _deliver(client, pid, A_1={4: 300, **CONDITIONER})
    assert _behind(client, pid) == ["A-1"] and _order(client, done["work_order_id"])["family_behind"] == 1
    # A third that changes something else leaves it shown; the old name and category back settle it.
    _deliver(client, pid, A_1={4: 350, **CONDITIONER})
    assert _behind(client, pid) == ["A-1"]
    _deliver(client, pid, A_1={4: 350})
    assert _behind(client, pid) == []


def test_a_person_settles_it_by_confirming_or_setting_the_family(client, token, project):
    pid, ids = _setup(client, token)
    with store.writing() as conn:
        conn.execute("UPDATE product SET classification = 'proposed' WHERE id = ?", (ids["Shampoo New"],))
    _deliver(client, pid, A_1=CONDITIONER, A_2={1: "Conditioner Kids"}, A_4={1: "Conditioner New"})
    assert _behind(client, pid) == ["A-1", "A-2", "A-4"]

    def confirm(listed: list[str] | None) -> int:
        return _ok(client.post(f"{API}/portfolios/{pid}/classify/confirm", json={"product_ids": listed},
                               headers=H))["confirmed"]

    # "Confirm all proposals" is no look at a single product.
    assert confirm(None) == 1 and _behind(client, pid) == ["A-1", "A-2", "A-4"]
    # Confirmed already, and confirmed for what it is now.
    assert confirm([ids["Shampoo Mild"]]) == 1 and _behind(client, pid) == ["A-2", "A-4"]
    assert confirm([ids["Shampoo Mild"]]) == 0
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide", headers=H, json={
        "product_ids": [ids["Shampoo Kids"]], "family": "Conditioner", "state": "confirmed"}))
    assert _behind(client, pid) == ["A-4"]
    # Back to pending has no family to check; the next proposal is made on the data as they are.
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide", headers=H, json={
        "product_ids": [ids["Shampoo New"]], "family": None, "state": "pending"}))
    assert _behind(client, pid) == []
    _ok(client.post(f"{API}/portfolios/{pid}/classify/apply", headers=H, json={
        "decisions": [{"product_id": ids["Shampoo New"], "family": "Conditioner", "note": ""}]}))
    assert _behind(client, pid) == []
    _deliver(client, pid, A_1=CONDITIONER, A_2={1: "Conditioner Kids"}, A_4={1: "Hand soap New"})
    assert _behind(client, pid) == ["A-4"]


def test_a_family_proposed_while_a_delivery_came_in_is_set_on_what_the_model_saw(client, token, project):
    pid, ids = _setup(client, token)
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide", headers=H, json={
        "product_ids": [ids["Shampoo New"]], "family": None, "state": "pending"}))
    (shown,) = _ok(client.get(f"{API}/portfolios/{pid}/classify/pending", headers=H))["items"]
    _deliver(client, pid, A_4={1: "Conditioner New"})  # while the model answers
    _ok(client.post(f"{API}/portfolios/{pid}/classify/apply", headers=H, json={"decisions": [
        {"product_id": shown["product_id"], "revision_id": shown["revision_id"], "family": "Shampoo", "note": ""}]}))
    assert _behind(client, pid) == ["A-4"]


def test_a_file_from_before_counts_its_families_from_its_data_then(client, token, project):
    """When an older file's families were set is not on record: it opens with nothing marked, and the next delivery
    with a new name is."""
    import sqlite3

    from prism_lca.orchestration import schema

    pid, _ids = _setup(client, token)
    # The file without the column, then the migration that adds it, run on the file. Only that one: later migrations
    # create tables and columns, which cannot be created twice, so the file is not set back a version as a whole.
    conn = sqlite3.connect(store.data_dir() / store.DB_NAME)
    conn.execute("ALTER TABLE product DROP COLUMN family_revision_id")
    conn.executescript(next(m for m in schema.MIGRATIONS if "ADD COLUMN family_revision_id" in m))
    conn.close()
    assert _behind(client, pid) == []
    _deliver(client, pid, A_1=CONDITIONER)
    assert _behind(client, pid) == ["A-1"]
