"""The model index (orchestration/model_index/index.py): rows from a real model, fresh while the model hash holds,
indexed again after an edit, following a rename and forgetting a deleted model. And its fence: the index knows
models only — nothing of products, so it can move into the core as it is."""
from __future__ import annotations

import ast
from pathlib import Path

import pytest
from maintenance_model import DB, build, post

from prism_lca.engine import reservation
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
