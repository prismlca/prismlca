"""The model index (orchestration/model_index/index.py): rows from a real model, fresh while the model hash holds,
indexed again after an edit, following a rename and forgetting a deleted model. And its fence: the index knows
models only — nothing of products, so it can move into the core as it is."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest
from maintenance_model import DB, build, post

from prism_lca.engine import fingerprint_witness, model_fingerprint, reservation
from prism_lca.orchestration import store
from prism_lca.orchestration.model_index import index
from prism_lca.orchestration.model_index.fields import model_context
from prism_lca.orchestration.model_index.filter import compile as fc

PACKAGE = Path(__file__).resolve().parents[1] / "src" / "prism_lca" / "orchestration" / "model_index"
PRODUCT_TABLES = ("product", "binding", "portfolio", "task", "run", "work_order", "assumption", "knowledge")


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _rows(table: str, model: str = DB) -> list[dict]:
    with store.reading() as conn:
        return [dict(r) for r in conn.execute(f"SELECT * FROM {table} WHERE model = ?", (model,))]


def test_the_index_holds_the_models_processes_inputs_and_tags(client, token, project):
    build(client, token)
    assert index.refresh([DB]) == {"fresh": 0, "reindexed": 1, "unchecked": 0, "failed": []}
    (model,) = _rows("idx_model")
    assert model["reference_code"] == "fill" and model["processes"] == 2 and model["stale"] == 0
    inputs = {(i["process_code"], i["input_code"]): i for i in _rows("idx_input")}
    elec = inputs[("fill", "elec-de")]
    assert (elec["is_reference"], elec["boundary"], elec["input_location"], elec["cpc"], elec["material"]) == (
        1, 1, "DE", "17100", "electricity")
    assert inputs[("bottle", "hdpe")]["material"] == "plastic"
    assert inputs[("bottle", "elec-de")]["formula"] == "b / 100"
    assert inputs[("fill", "bottle")]["boundary"] == 0
    assert inputs[("bottle", "part")]["material"] is None  # the library part has no CPC code: unknown
    assert [(t["process_code"], t["dimension"], t["value"]) for t in _rows("idx_tag")] == [
        ("bottle", "Life-cycle phase", "Production")]


def test_fresh_while_the_hash_holds_and_again_after_an_edit(client, token, project):
    build(client, token)
    index.refresh([DB])
    assert index.refresh([DB])["fresh"] == 1
    post(client, token, "/api/v1/model/exchanges/amount",
         {"activity_database": DB, "activity_code": "fill", "uid": "fill-1", "amount": 0.07})
    assert index.refresh([DB])["reindexed"] == 1
    amounts = {i["uid"]: i["amount"] for i in _rows("idx_input")}
    assert amounts["fill-1"] == pytest.approx(0.07)


def test_a_rename_carries_the_rows_and_marks_them_stale_and_a_deletion_forgets_them(client, token, project):
    build(client, token)
    index.refresh([DB])
    post(client, token, "/api/v1/databases/foreground/rename", {"database": DB, "name": "fg2"})
    assert _rows("idx_model") == []
    (renamed,) = _rows("idx_model", "fg2")
    assert renamed["stale"] == 1
    with store.reading() as conn:
        out = fc.evaluate(conn, model_context(), 'inputs.any(material = "plastic")')
    assert out["counts"]["unknown"] == 1  # stale rows are no evidence
    assert index.refresh(["fg2"])["reindexed"] == 1
    post(client, token, "/api/v1/databases/foreground/delete", {"database": "fg2"})
    assert _rows("idx_model", "fg2") == [] and _rows("idx_input", "fg2") == []


def test_a_model_that_is_gone_is_forgotten_with_a_reason(client, token, project):
    build(client, token)
    index.refresh([DB])
    out = index.refresh(["nope"])
    assert out["failed"] == [{"model": "nope", "reason": "the model does not exist"}]


def _hashed(monkeypatch) -> list[str]:
    """The models whose hash a refresh computes from here on."""
    seen: list[str] = []
    real = model_fingerprint.Reader.model_hash_and_reads
    monkeypatch.setattr(model_fingerprint.Reader, "model_hash_and_reads",
                        lambda reader, m: seen.append(m) or real(reader, m))
    return seen


def test_an_unchanged_model_is_taken_by_its_stamp_without_being_read(client, token, project, monkeypatch):
    build(client, token)
    build(client, token, db="fg2")
    index.refresh([DB, "fg2"])
    (row,) = _rows("idx_model")
    assert row["stamp"] and json.loads(row["reads"]) == ["bg", "biosphere", "biosphere3", "lib"]
    hashed = _hashed(monkeypatch)
    assert index.refresh([DB, "fg2"]) == {"fresh": 2, "reindexed": 0, "unchecked": 0, "failed": []}
    assert hashed == []
    post(client, token, "/api/v1/model/exchanges/amount",
         {"activity_database": DB, "activity_code": "fill", "uid": "fill-1", "amount": 0.07})
    assert index.refresh([DB, "fg2"]) == {"fresh": 1, "reindexed": 1, "unchecked": 0, "failed": []}
    assert hashed == [DB]


def test_a_change_only_a_store_holds_is_indexed_again(client, token, project):
    """A tag lives beside the inventory: Brightway's mark does not move, the stamp does."""
    build(client, token)
    index.refresh([DB])
    post(client, token, "/api/v1/model/tags", {"database": DB, "code": "fill", "dimension": "Material", "value": "Glass"})
    assert index.refresh([DB])["reindexed"] == 1
    assert ("fill", "Material", "Glass") in [(t["process_code"], t["dimension"], t["value"]) for t in _rows("idx_tag")]


def test_without_a_stamp_or_marked_changed_the_hash_decides(client, token, project, monkeypatch):
    """Rows from a build before stamps, a row marked changed, and a stamp that cannot be taken: each compared by
    the hash — fresh, since the model is the same —, and the stamp is there again for the next refresh."""
    build(client, token)
    index.refresh([DB])
    hashed = _hashed(monkeypatch)
    with store.writing() as conn:
        conn.execute("UPDATE idx_model SET stamp = NULL, reads = NULL")
    assert index.refresh([DB])["fresh"] == 1 and hashed == [DB]
    with store.writing() as conn:
        index.mark_stale(conn, DB)
    assert index.refresh([DB])["fresh"] == 1 and hashed == [DB, DB]
    assert index.refresh([DB])["fresh"] == 1 and hashed == [DB, DB]

    def broken(*_args, **_kwargs):
        raise RuntimeError("no stamp today")

    monkeypatch.setattr(fingerprint_witness, "stamps", broken)
    assert index.refresh([DB]) == {"fresh": 1, "reindexed": 0, "unchecked": 0, "failed": []}
    assert hashed == [DB, DB, DB]
    (row,) = _rows("idx_model")
    assert row["stamp"] is None and row["stale"] == 0


def test_rows_an_older_reference_rule_left_are_read_again_once(client, token, project):
    """The index's own copy of the reference rule could name another process than the view (an exchange whose
    process is gone, a type column that disagrees with the data). The model hash stayed when the index took the
    view's rule, and rows are kept while it holds — so the migration empties the stored hash: the next refresh
    indexes the model again, and its results, keyed by the model hash, are still there."""
    import sqlite3

    build(client, token)
    index.refresh([DB])
    (indexed,) = _rows("idx_model")
    with store.writing() as conn:
        # What the older rule could leave behind: another process recorded as the reference.
        conn.execute("UPDATE idx_model SET reference_code = 'bottle' WHERE model = ?", (DB,))
        conn.execute("UPDATE idx_process SET is_reference = (code = 'bottle') WHERE model = ?", (DB,))
        conn.execute("UPDATE idx_input SET is_reference = (process_code = 'bottle') WHERE model = ?", (DB,))
        conn.execute(
            "INSERT INTO idx_result (model, scenario, demand, method, score, unit, fingerprint, computed_at, "
            "model_hash, method_hash) VALUES (?, '', '{}', '[\"m\"]', 1.5, 'kg', ?, '2026-12-05T18:00:00', ?, 'h')",
            (DB, indexed["fingerprint"], indexed["fingerprint"]))
    assert index.refresh([DB])["fresh"] == 1  # the hash holds, so the rows stay as they are
    assert _rows("idx_model")[0]["reference_code"] == "bottle"

    conn = sqlite3.connect(store.data_dir() / store.DB_NAME)
    conn.execute("ALTER TABLE product DROP COLUMN family_revision_id")  # what a later step adds, it adds again
    conn.execute("PRAGMA user_version = 9")  # a file from the build before the reference rule changed
    conn.close()
    with store.reading():
        pass  # opening brings the file up to date
    (row,) = _rows("idx_model")
    assert (row["fingerprint"], row["stamp"], row["stale"]) == ("", None, 1)
    assert index.refresh([DB]) == {"fresh": 0, "reindexed": 1, "unchecked": 0, "failed": []}

    (row,) = _rows("idx_model")
    assert (row["reference_code"], row["fingerprint"], row["stale"]) == ("fill", indexed["fingerprint"], 0)
    assert {p["code"] for p in _rows("idx_process") if p["is_reference"]} == {"fill"}
    assert {i["process_code"] for i in _rows("idx_input") if i["is_reference"]} == {"fill"}
    assert [(r["score"], r["model_hash"]) for r in _rows("idx_result")] == [(1.5, indexed["fingerprint"])]


class _Frozen:
    """A clock that does not move between two looks, as Windows' does within its 15.6 ms tick."""

    @staticmethod
    def monotonic() -> float:
        return 100.0


def test_a_budget_leaves_the_rest_for_the_next_refresh(client, token, project, monkeypatch):
    """No time at all compares nothing, by the hash or by the stamp — also on a clock that has not moved yet."""
    build(client, token)
    build(client, token, db="fg2")
    monkeypatch.setattr(index, "time", _Frozen())
    assert index.refresh([DB, "fg2"], budget_s=0.0)["unchecked"] == 2
    index.refresh([DB, "fg2"])
    assert index.refresh([DB, "fg2"], budget_s=0.0)["unchecked"] == 2


def _imports(path: Path) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
        elif isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
    return out


def test_the_index_knows_models_only():
    for path in PACKAGE.rglob("*.py"):
        reached = {m for m in _imports(path) if m.startswith("prism_lca.orchestration")}
        allowed = {"prism_lca.orchestration"} | {m for m in reached if m.startswith("prism_lca.orchestration.model_index")}
        assert reached <= allowed, f"{path.name} imports {reached - allowed}: the model index must not depend on the " \
                                   "rest of the orchestration (it has to move into the core as it is)"
        text = path.read_text(encoding="utf-8")
        for table in PRODUCT_TABLES:
            for pattern in (f"FROM {table} ", f"JOIN {table} ", f"INTO {table} "):
                assert pattern not in text, f"{path.name} names the product-side table {table!r}"
        if "from prism_lca.orchestration import" in text:
            line = next(x for x in text.splitlines() if x.startswith("from prism_lca.orchestration import"))
            assert line.strip() == "from prism_lca.orchestration import store", (
                f"{path.name}: only the store may be imported from the orchestration package")
