"""The shared JSON-store base and the per-model registry — the guards that keep them honest.

Two bug classes this file exists for. First, the shipped one: a per-model store that the
rename/delete cascade forgot (deleting model "X" left its reports behind, and a new model named "X"
resurrected them). The registry test seeds EVERY registered store and walks the real cascade; the
static test fails when a store module grows a ``rename_database`` that is not registered. Second,
the silent one: twelve hand-rolled ``_load`` copies had drifted into five error policies — the
policy tests pin what each policy means, and the format test pins that the base writes exactly the
bytes the hand-rolled writers wrote (the on-disk format is a compatibility surface).
"""

from __future__ import annotations

import ast
import json
from dataclasses import replace
from pathlib import Path

import pytest

from prism_lca.engine._store import JsonFileStore, per_model_stores, read_json, write_json_atomic
from prism_lca.errors import PrismError


class TestLoadPolicies:
    def test_missing_file_yields_default(self, tmp_path: Path):
        assert read_json(tmp_path / "gone.json", default={"a": 1}) == {"a": 1}

    def test_propagate_raises_on_corrupt(self, tmp_path: Path):
        p = tmp_path / "broken.json"
        p.write_text("{not json", encoding="utf-8")
        with pytest.raises(json.JSONDecodeError):
            read_json(p, default={})

    def test_empty_io_swallows_corrupt_but_returns_default(self, tmp_path: Path):
        p = tmp_path / "broken.json"
        p.write_text("{not json", encoding="utf-8")
        assert read_json(p, default={"fresh": True}, on_error="empty_io") == {"fresh": True}

    def test_report_store_still_refuses_a_corrupt_file(self, project):
        # THE policy that must never regress: treating a corrupt reports.json as `{}` would let the
        # very next "create report" atomically replace every report in the project.
        from prism_lca.engine._store import prism_meta_dir
        from prism_lca.engine.report_store import ReportStore

        path = prism_meta_dir() / "reports.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("{definitely not json", encoding="utf-8")
        try:
            with pytest.raises(PrismError) as excinfo:
                ReportStore().list_reports("whatever")
            assert excinfo.value.code == "report_store_unreadable"
        finally:
            path.unlink()


class TestOnDiskFormat:
    def test_write_matches_the_hand_rolled_serialisation(self, tmp_path: Path):
        # Byte-identical to what every store wrote before the base existed:
        # json.dumps(data, ensure_ascii=False, indent=1) — indent 1, unicode kept literal.
        data = {"müsli/ä": [{"dimension": "Life-cycle phase", "value": "Prodüktion"}]}
        p = tmp_path / "x.json"
        write_json_atomic(p, data)
        assert p.read_text(encoding="utf-8") == json.dumps(data, ensure_ascii=False, indent=1)
        assert not p.with_name("x.json.tmp").exists(), "the tmp file must be replaced, not left behind"

    def test_store_lock_is_per_class_and_reentrant(self):
        class _A(JsonFileStore):
            FILENAME = "never-written-a.json"

        class _B(JsonFileStore):
            FILENAME = "never-written-b.json"

        assert _A()._lock is _A()._lock, "stateless instances must share one lock"
        assert _A()._lock is not _B()._lock, "two stores must not serialise each other"
        with _A()._lock:
            with _A()._lock:  # a locked mutator may call _load, which may write a migration back
                pass


def _seed_binding(name: str) -> None:
    """A product of an orchestration portfolio bound to the model, written as the mode's own rows."""
    import uuid

    from prism_lca.orchestration import store as orchestration

    ids = {k: uuid.uuid4().hex for k in ("portfolio", "source", "snapshot", "product", "revision", "binding")}
    with orchestration.writing() as conn:
        conn.execute("INSERT INTO portfolio (id, name, created_at) VALUES (?, ?, 'now')", (ids["portfolio"], name))
        conn.execute("INSERT INTO source (id, portfolio_id, adapter, label, mapping, created_at) "
                     "VALUES (?, ?, 'file', 'l', '{}', 'now')", (ids["source"], ids["portfolio"]))
        conn.execute("INSERT INTO source_snapshot (id, source_id, taken_at, origin, stats) VALUES (?, ?, 'now', '{}', '{}')",
                     (ids["snapshot"], ids["source"]))
        conn.execute("INSERT INTO product (id, portfolio_id, source_id, external_key) VALUES (?, ?, ?, ?)",
                     (ids["product"], ids["portfolio"], ids["source"], name))
        conn.execute("INSERT INTO product_revision (id, product_id, snapshot_id, content_hash, raw, normalized, "
                     "provenance, created_at) VALUES (?, ?, ?, 'h', '{}', '{}', '{}', 'now')",
                     (ids["revision"], ids["product"], ids["snapshot"]))
        conn.execute("INSERT INTO binding (id, product_id, database, birth, state, product_revision_id, updated_at) "
                     "VALUES (?, ?, ?, ?, 'incomplete', ?, 'now')",
                     (ids["binding"], ids["product"], name, ids["binding"], ids["revision"]))


def _bound(db: str) -> bool:
    from prism_lca.orchestration import store as orchestration

    with orchestration.reading() as conn:
        return conn is not None and conn.execute(
            "SELECT 1 FROM binding WHERE database = ? AND state != 'deleted'", (db,)
        ).fetchone() is not None


def _seed_every_store(name: str) -> dict:
    """Give model ``name`` data in every registered store; returns, per store, "does the model have it?".

    The model gets one process, ``c1``: a tag belongs to a model by its process codes."""
    from prism_lca.engine import model_folders, parameter_groups
    from prism_lca.engine.bootstrap import get_bd
    from prism_lca.engine.chat_store import ChatStore
    from prism_lca.engine.report_store import ReportStore
    from prism_lca.engine.research_log import ResearchLogStore
    from prism_lca.engine.review_log import ReviewLogStore
    from prism_lca.engine.scenarios import ScenarioStore
    from prism_lca.engine.study import StudyMetaStore
    from prism_lca.engine.tag_groups import TagGroupStore
    from prism_lca.engine.tags import TagStore
    from prism_lca.engine.view_store import ViewStore

    get_bd().Database(name).new_activity(code="c1", name="p", unit="kilogram", type="process").save()
    TagStore().add(name, "c1", "phase", "Production")
    # A group no process carries: the list follows the tags, so only a prepared group shows the store's own share.
    TagGroupStore().create_group(name, "Supplier")
    TagGroupStore().add_value(name, "Supplier", "Acme")
    ChatStore().create_chat(name, "hello")
    parameter_groups.create(name, "Masses")
    ScenarioStore().create(name, "High demand")
    StudyMetaStore().update(name, {"goal": "registry guard"})
    ReportStore().create(name, name="Guard report")
    ResearchLogStore().record(name, [{"question": "q?", "findings": [{"text": "f", "sources": []}]}])
    ReviewLogStore().record_review(name, "looks fine")
    ViewStore().put(name, {"layout": {"c1": [0, 0]}})
    folder = model_folders.create(f"Folder of {name}")
    model_folders.assign(name, folder["id"])
    _seed_binding(name)

    seeded = {
        "tags": lambda db: bool(TagStore().list_for(db, "c1")),
        "tag_groups": lambda db: any(
            g["name"] == "Supplier" and g["values"] == ["Acme"] for g in TagGroupStore().list_groups(db)
        ),
        "chats": lambda db: bool(ChatStore().list_chats(db)),
        "parameter_groups": lambda db: bool(parameter_groups.list_groups(db)),
        "scenarios": lambda db: bool(ScenarioStore().list_all(db)),
        "study": lambda db: bool(StudyMetaStore().get(db)),
        "reports": lambda db: bool(ReportStore().list_reports(db)),
        "research_log": lambda db: bool(ResearchLogStore().list(db)),
        "review_log": lambda db: bool(ReviewLogStore().list(db)),
        "views": lambda db: bool(ViewStore().get(db)),
        "model_folders": lambda db: db in model_folders.state()["of"],
        "orchestration_bindings": _bound,
    }
    assert set(seeded) == {s.name for s in per_model_stores()}, (
        "a store joined (or left) the registry — seed it here so the cascade walk covers it"
    )
    for store, has in seeded.items():
        assert has(name), f"seeding failed for {store}"
    return seeded


def _break(monkeypatch: pytest.MonkeyPatch, broken: str, move: str) -> None:
    """Let one store of the registry fail at ``move`` ("rename" or "remove"); the others stay real."""
    from prism_lca.engine import _store

    def fail(*_names: str) -> None:
        raise OSError("disk full")

    stores = [replace(s, **{move: fail}) if s.name == broken else s for s in per_model_stores()]
    monkeypatch.setattr(_store, "per_model_stores", lambda: stores)


class TestPerModelRegistry:
    def test_cascade_covers_every_registered_store(self, project):
        """Seed every registry store, rename through the REAL repository cascade, then delete —
        nothing may strand under the old name, survive the delete, or resurrect under a re-created
        model of the same name."""
        from prism_lca.engine.brightway_repository import BrightwayRepository

        repo = BrightwayRepository()
        old, new = "registry-model", "registry-model-renamed"
        repo.create_foreground_database(old)
        seeded = _seed_every_store(old)

        repo.rename_foreground_database(old, new)
        for name, has in seeded.items():
            assert has(new), f"{name} did not follow the rename"
            assert not has(old), f"{name} stranded under the dead old name"

        repo.delete_foreground_database(new)
        for name, has in seeded.items():
            assert not has(new), f"{name} survived the delete"
        repo.create_foreground_database(new)
        for name, has in seeded.items():
            assert not has(new), f"{name} resurrected on a re-created model of the same name"

    @pytest.mark.parametrize("broken", [s.name for s in per_model_stores()])
    def test_a_store_that_fails_does_not_keep_the_others_from_following(self, client, token, project, monkeypatch, broken):
        """The model has its new name before the stores move. A failing one stays behind alone, the answer
        names it, the route still finishes (search index, audit, undo steps) — and renaming back brings the
        model's data together again."""
        from prism_lca.engine import lca
        from prism_lca.engine.chat_store import ChatStore
        from prism_lca.engine.view_store import ViewStore

        old, new = f"half {broken}", f"half {broken} renamed"
        repo = client.app.state.repository
        repo.create_foreground_database(old)
        seeded = _seed_every_store(old)
        cleared: list[object] = []
        real_clear = lca.invalidate_lca_cache
        monkeypatch.setattr(lca, "invalidate_lca_cache", lambda *a, **k: (cleared.append(a), real_clear(*a, **k)))
        forgotten: list[str] = []
        monkeypatch.setattr(client.app.state.command_bus, "forget_model", forgotten.append)

        def rename(source: str, name: str) -> dict:
            answer = client.post("/api/v1/databases/foreground/rename", json={"database": source, "name": name},
                                 headers=token)
            assert answer.status_code == 200, answer.text
            return answer.json()

        with monkeypatch.context() as m:
            _break(m, broken, "rename")
            answer = rename(old, new)
        assert answer["name"] == new
        assert f"{broken.replace('_', ' ')} (disk full)" in answer["warning"]
        for name, has in seeded.items():
            assert has(old if name == broken else new), f"{name} is not where it belongs"
            assert not has(new if name == broken else old), f"{name} is in both places"
        assert cleared, "the calculation caches were not cleared"
        assert forgotten == [old]

        # The app itself writes under the new name as soon as the model is on screen.
        if broken == "views":
            ViewStore().put(new, {"reference": "x", "layout": {"c1": [9, 9]}})
        if broken == "chats":
            ChatStore().create_chat(new, "meanwhile")

        assert "warning" not in rename(new, old)
        if broken == "views":
            assert ViewStore().get(old) == {"layout": {"c1": [0, 0]}, "reference": "x"}
        if broken == "chats":
            assert [c["title"] for c in ChatStore().list_chats(old)] == ["meanwhile", "hello"]
        for name, has in seeded.items():
            assert has(old), f"{name} did not come back together"
            assert not has(new)

    @pytest.mark.parametrize("broken", [s.name for s in per_model_stores()])
    def test_a_store_that_fails_does_not_keep_the_others_from_being_deleted(self, project, monkeypatch, broken):
        """What is left is named, and goes the way the warning says: a model of that name, deleted again."""
        from prism_lca.engine.brightway_repository import BrightwayRepository

        repo = BrightwayRepository()
        model = f"half gone {broken}"
        repo.create_foreground_database(model)
        seeded = _seed_every_store(model)
        with monkeypatch.context() as m:
            _break(m, broken, "remove")
            answer = repo.delete_foreground_database(model)
        assert answer["deleted"] == model
        assert f"{broken.replace('_', ' ')} (disk full)" in answer["warning"]

        # A tag belongs to a model by its process code, so the process is there again before we look.
        repo.create_foreground_database(model)
        assert [name for name, has in seeded.items() if has(model)] == [broken]
        assert repo.delete_foreground_database(model) == {"deleted": model}
        assert not any(has(model) for has in seeded.values())

    def test_the_way_back_is_open_to_a_name_no_model_is_given_today(self, client, token, project, monkeypatch):
        """Renaming is how an old name with a slash is repaired; when that fails half-way, it still goes back."""
        from prism_lca.engine.bootstrap import get_bd
        from prism_lca.engine.model_cascade import LEFT_UNDER_KEY

        old, new = "PET/bottle", "PET-bottle"
        client.app.state.repository.create_foreground_database(old)
        seeded = _seed_every_store(old)

        def rename(source: str, name: str):
            return client.post("/api/v1/databases/foreground/rename", json={"database": source, "name": name},
                               headers=token)

        with monkeypatch.context() as m:
            _break(m, "reports", "rename")
            assert "warning" in rename(old, new).json()
        assert rename(new, "PET/other").status_code == 400
        assert rename(new, old).status_code == 200
        assert all(has(old) for has in seeded.values())
        assert LEFT_UNDER_KEY not in get_bd().databases[old]
        assert rename(old, new).status_code == 200
        assert rename(new, old).status_code == 400, "whole again, the old name is refused like any other"

    def test_a_chat_file_that_stays_locked_goes_with_the_next_deletion(self, project, monkeypatch):
        from prism_lca.engine import chat_files
        from prism_lca.engine.brightway_repository import BrightwayRepository
        from prism_lca.engine.chat_store import ChatStore

        repo = BrightwayRepository()
        repo.create_foreground_database("locked chat")
        free, held = (ChatStore().create_chat("locked chat", t)["id"] for t in ("free", "held"))
        real = chat_files.delete_chat

        def delete(chat_id: str) -> None:
            if chat_id == held:
                raise PermissionError("in use")
            real(chat_id)

        with monkeypatch.context() as m:
            m.setattr(chat_files, "delete_chat", delete)
            assert "chats (in use)" in repo.delete_foreground_database("locked chat")["warning"]
        assert chat_files.read_chat(free) is None
        assert [c["id"] for c in ChatStore().list_chats("locked chat")] == [held]

        repo.create_foreground_database("locked chat")
        assert "warning" not in repo.delete_foreground_database("locked chat")
        assert chat_files.read_chat(held) is None

    @pytest.mark.parametrize("back_as", ["aside-model", "aside-model (2)"])
    def test_every_registered_store_is_set_aside_and_put_back(self, project, back_as):
        """What a deletion that can be taken back keeps: every registered store's share, read before the
        delete and put back after it — under the old name, or another one when the old one was taken."""
        from prism_lca.engine import model_aside
        from prism_lca.engine.bootstrap import get_bd
        from prism_lca.engine.brightway_repository import BrightwayRepository

        repo = BrightwayRepository()
        name = "aside-model"
        repo.create_foreground_database(name)
        seeded = _seed_every_store(name)

        aside = model_aside.set_aside(name)
        repo.delete_foreground_database(name)
        for store, has in seeded.items():
            assert not has(name), f"{store} survived the delete"

        repo.create_foreground_database(back_as)
        get_bd().Database(back_as).new_activity(code="c1", name="p", unit="kilogram", type="process").save()
        assert model_aside.put_back(aside, back_as)
        for store, has in seeded.items():
            assert has(back_as), f"{store} was not put back"
        if back_as != name:
            for store, has in seeded.items():
                assert not has(name), f"{store} came back under the old name"

    def test_every_per_model_store_module_is_registered(self):
        """Static guard: a module under engine/ that defines a per-model lifecycle move
        (``rename_database``) must appear in the registry — this is the test that fails when the
        NEXT store is written and the cascade is forgotten."""
        engine = Path(__file__).resolve().parents[1] / "src" / "prism_lca" / "engine"
        offering: set[str] = set()
        for path in engine.glob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            for node in ast.walk(tree):
                if isinstance(node, ast.FunctionDef) and node.name == "rename_database":
                    offering.add(path.stem)
        registered_modules = {
            "tags", "tag_groups", "chat_store", "parameter_groups", "scenarios", "study",
            "report_store", "research_log", "review_log", "view_store", "model_folders",
        }
        assert {s.name for s in per_model_stores()} == {
            "tags", "tag_groups", "chats", "parameter_groups", "scenarios", "study",
            "reports", "research_log", "review_log", "views", "model_folders", "orchestration_bindings",
        }
        assert offering == registered_modules, (
            f"store modules with rename_database {sorted(offering)} != registered {sorted(registered_modules)} "
            "— register the new store in per_model_stores() (and seed it in the cascade test above)"
        )
