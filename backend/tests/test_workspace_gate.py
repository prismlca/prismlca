"""A workspace switch never falls inside a store operation (engine/workspace_gate.py).

The stores under ``prism_meta`` find their folder through the active workspace each time they open a file; a switch
between a store's read and its write took what was read in one workspace into the other.
"""
from __future__ import annotations

import ast
import asyncio
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest

from prism_lca.engine import off_loop_lock, workspace_gate
from prism_lca.engine.workspace_gate import StoreLock
from prism_lca.errors import PrismError

#: Long enough for a thread that nothing holds back to get through: what the tests below wait before they say it
#: was held back.
SETTLE_S = 0.3


def _started(fn: Callable[[], None]) -> threading.Thread:
    thread = threading.Thread(target=fn, daemon=True)
    thread.start()
    return thread


def _store_operation(lock: StoreLock, done: list[str], label: str = "store") -> Callable[[], None]:
    def run() -> None:
        with lock:
            done.append(label)

    return run


def _switch(done: list[str], *, hold: threading.Event | None = None, inside: threading.Event | None = None):
    def run() -> None:
        with workspace_gate.switching():
            if inside is not None:
                inside.set()
            if hold is not None:
                assert hold.wait(10)
            done.append("switch")

    return run


def _until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 10
    while not condition():
        assert time.monotonic() < deadline
        time.sleep(0.01)


class TestTheGate:
    def test_operations_of_two_stores_run_side_by_side(self):
        done: list[str] = []
        with StoreLock("one"):
            thread = _started(_store_operation(StoreLock("two"), done))
            thread.join(10)
        assert done == ["store"], "a store operation waited for another store's"

    def test_a_switch_waits_for_the_store_operation_under_way(self):
        done: list[str] = []
        with StoreLock("store"):
            thread = _started(_switch(done))
            time.sleep(SETTLE_S)
            assert done == [], "the switch fell into the store operation"
        thread.join(10)
        assert done == ["switch"]

    def test_a_store_operation_waits_for_a_switch_under_way(self):
        done: list[str] = []
        hold, inside = threading.Event(), threading.Event()
        switch = _started(_switch(done, hold=hold, inside=inside))
        assert inside.wait(10)
        store = _started(_store_operation(StoreLock("store"), done))
        time.sleep(SETTLE_S)
        assert done == [], "a store operation started in the middle of a switch"
        hold.set()
        switch.join(10)
        store.join(10)
        assert done == ["switch", "store"]

    def test_a_waiting_switch_goes_before_the_store_operations_that_come_after_it(self):
        """A chat that saves every few hundred milliseconds must not keep a switch out for good."""
        done: list[str] = []
        with StoreLock("first"):
            switch = _started(_switch(done))
            _until(lambda: workspace_gate._GATE._waiting == 1)
            later = _started(_store_operation(StoreLock("later"), done))
            time.sleep(SETTLE_S)
            assert done == []
        switch.join(10)
        later.join(10)
        assert done == ["switch", "store"]

    def test_the_switching_thread_may_use_the_stores_and_switch_again(self):
        with workspace_gate.switching():
            with StoreLock("store"), workspace_gate.switching():
                pass
        # and nothing is left held: another thread switches
        done: list[str] = []
        _started(_switch(done)).join(10)
        assert done == ["switch"]

    def test_a_store_operation_may_take_its_lock_and_another_store_s_again(self):
        first = StoreLock("first")
        with first, workspace_gate.one_workspace(), StoreLock("second"), first:
            pass
        done: list[str] = []
        _started(_switch(done)).join(10)
        assert done == ["switch"]

    def test_a_switch_from_inside_a_store_operation_is_refused(self):
        """It would wait for itself."""
        with StoreLock("store"):
            with pytest.raises(RuntimeError, match="inside a store operation"):
                with workspace_gate.switching():
                    pass
        with workspace_gate.switching():
            pass

    def test_a_switch_that_waits_too_long_gives_up_and_lets_the_stores_go_on(self, monkeypatch):
        """The bound on a store operation that, against the lock order, waits for what the switch holds."""
        monkeypatch.setattr(workspace_gate, "SWITCH_WAIT_S", 0.2)
        refused: list[str] = []
        done: list[str] = []

        def switch() -> None:
            try:
                with workspace_gate.switching():
                    done.append("switch")
            except PrismError as exc:
                refused.append(exc.code)

        with StoreLock("stuck"):
            thread = _started(switch)
            _until(lambda: workspace_gate._GATE._waiting == 1)
            held_back = _started(_store_operation(StoreLock("other"), done))
            thread.join(10)
            held_back.join(10)
        assert refused == ["workspace_busy"]
        assert done == ["store"]

    def test_the_project_lock_taken_inside_a_store_operation_is_noted(self):
        from prism_lca.engine.commands import PROJECT_LOCK

        with PROJECT_LOCK, StoreLock("store"), PROJECT_LOCK:
            pass
        with workspace_gate.switching(), StoreLock("store"), PROJECT_LOCK:
            pass
        assert off_loop_lock.taken_out_of_order == [], "taken before the store's lock is the order"

        with StoreLock("store"), PROJECT_LOCK:
            pass
        noted = list(off_loop_lock.taken_out_of_order)
        off_loop_lock.taken_out_of_order.clear()  # noted on purpose; the suite's own check would fail the test
        assert len(noted) == 1
        assert noted[0].startswith("project lock after a store's lock: ")
        assert "test_workspace_gate.py" in noted[0]

    def test_a_store_lock_taken_on_the_event_loop_is_noted(self):
        async def on_the_loop() -> None:
            with StoreLock("views"):
                pass

        asyncio.run(on_the_loop())
        noted = list(off_loop_lock.taken_on_the_loop)
        off_loop_lock.taken_on_the_loop.clear()  # noted on purpose
        assert len(noted) == 1 and noted[0].startswith("views store lock: ")


def _workspace(client, token) -> str:
    name = "gate-" + uuid.uuid4().hex[:8]
    assert client.post("/api/v1/projects", json={"name": name}, headers=token).status_code == 200
    return name


def _activate(client, token, name: str) -> None:
    r = client.post(f"/api/v1/projects/{name}/activate", headers=token)
    assert r.status_code == 200, r.text


def test_a_chat_saved_while_the_user_switches_stays_whole_in_its_own_workspace(client, token, monkeypatch):
    """The chat store reads its file, the user switches, the store writes: the write went into the workspace
    switched to, over its chats. Now the switch waits for the write."""
    from prism_lca.engine.chat_store import ChatStore

    first, second = _workspace(client, token), _workspace(client, token)
    ChatStore().create_chat("Bottle", "kept in the second")
    _activate(client, token, first)

    load = ChatStore._load
    switched = threading.Event()
    threads: list[threading.Thread] = []

    def load_and_let_the_user_switch(self):
        data = load(self)
        if not threads:
            threads.append(_started(lambda: (_activate(client, token, second), switched.set())))
            assert not switched.wait(SETTLE_S), "the switch fell between the chat store's read and its write"
        return data

    monkeypatch.setattr(ChatStore, "_load", load_and_let_the_user_switch)
    ChatStore().create_chat("Bottle", "made in the first")
    monkeypatch.setattr(ChatStore, "_load", load)
    threads[0].join(30)
    assert switched.is_set()

    assert [c["title"] for c in ChatStore().list_chats("Bottle")] == ["kept in the second"]
    _activate(client, token, first)
    assert [c["title"] for c in ChatStore().list_chats("Bottle")] == ["made in the first"]


def test_a_store_write_waits_while_a_backup_is_copied_over_the_workspace(client, token, project, tmp_path, monkeypatch):
    """Restoring over an existing workspace makes it the active one for the copy. A view saved meanwhile went into
    the folder being copied over, and the copy could put the old file back over it, or the other way round."""
    import shutil

    from prism_lca.engine import maintenance
    from prism_lca.engine.bootstrap import get_bd
    from prism_lca.engine.view_store import ViewStore

    path = client.post("/api/v1/system/backup", json={"directory": str(tmp_path)}, headers=token).json()["path"]
    other = _workspace(client, token)  # the active one: the restore switches away from it and back

    copy = shutil.copytree
    saved = threading.Event()
    threads: list[threading.Thread] = []

    def copy_while_a_view_is_saved(*args, **kwargs):
        if threads:  # `copytree` calls itself for every subfolder, through the name patched here: one save, not one each
            return copy(*args, **kwargs)
        threads.append(_started(lambda: (ViewStore().put("Bottle", {"zoom": 2}), saved.set())))
        assert not saved.wait(SETTLE_S), "a store wrote into the workspace while the backup was copied over it"
        copied = copy(*args, **kwargs)
        assert not saved.is_set(), "a store wrote into the workspace before the restore had switched back"
        return copied

    monkeypatch.setattr(maintenance.shutil, "copytree", copy_while_a_view_is_saved)
    r = client.post(
        "/api/v1/projects/restore", json={"path": str(path), "project_name": project, "overwrite": True}, headers=token
    )
    assert r.status_code == 200, r.text
    threads[0].join(30)
    assert saved.is_set()
    assert get_bd().projects.current == other
    assert ViewStore().get("Bottle") == {"zoom": 2}, "the view belongs to the workspace it was saved in"
    _activate(client, token, project)
    assert ViewStore().get("Bottle") == {}


def test_a_request_that_named_its_workspace_is_refused_after_waiting_behind_a_switch(client, token):
    """A chat run or an MCP session names its workspace. Held back by a switch, its store write would otherwise go
    on in the workspace switched to, into a model of the same name there."""
    from prism_lca.engine import commands
    from prism_lca.engine.view_store import ViewStore

    first, second = _workspace(client, token), _workspace(client, token)
    _activate(client, token, first)
    outcome: list[str] = []

    def save_a_view() -> None:
        commands.CURRENT_PROJECT.set(first)
        try:
            ViewStore().put("Bottle", {"zoom": 2})
            outcome.append("written")
        except PrismError as exc:
            outcome.append(exc.code)

    with workspace_gate.switching():
        thread = _started(save_a_view)
        time.sleep(SETTLE_S)
        workspace_gate.set_current(second)
    thread.join(10)
    assert outcome == ["project_changed"]
    assert ViewStore().get("Bottle") == {}


def test_a_scenario_file_migrated_on_reading_is_written_into_the_workspace_it_was_read_in(client, token, monkeypatch):
    """Scenarios of an older format are rewritten when they are read. The read takes no lock; a switch after it
    wrote the old workspace's scenarios over the new one's."""
    import json

    from prism_lca.engine._store import prism_meta_dir
    from prism_lca.engine.scenarios import ScenarioStore

    first, second = _workspace(client, token), _workspace(client, token)
    ScenarioStore().create("Bottle", "kept in the second")
    _activate(client, token, first)
    legacy = prism_meta_dir() / "scenarios.json"
    legacy.parent.mkdir(parents=True, exist_ok=True)
    legacy.write_text(json.dumps({"old": {"description": "", "overrides": {}, "database": "Bottle"}}), encoding="utf-8")

    migrate = ScenarioStore._migrate
    calls: list[int] = []

    def migrate_and_let_the_user_switch(self, raw):
        if not calls:
            calls.append(1)
            _activate(client, token, second)  # nothing held yet: the switch goes through
        return migrate(self, raw)

    monkeypatch.setattr(ScenarioStore, "_migrate", migrate_and_let_the_user_switch)
    ScenarioStore().list_all("Bottle")
    monkeypatch.setattr(ScenarioStore, "_migrate", migrate)

    assert [s["name"] for s in ScenarioStore().list_all("Bottle")] == ["kept in the second"]
    _activate(client, token, first)
    assert [s["name"] for s in ScenarioStore().list_all("Bottle")] == ["old"]


def test_an_attachment_and_its_index_entry_land_in_one_workspace(client, token, monkeypatch):
    """Counting a PDF's pages takes up to a minute; a switch meanwhile left the file in one workspace and its
    index entry in the other."""
    from prism_lca.engine import attachments

    first, second = _workspace(client, token), _workspace(client, token)
    _activate(client, token, first)

    def measure_while_the_user_switches(path, kind):
        _activate(client, token, second)
        return {"pages": 1}

    monkeypatch.setattr(attachments, "measure", measure_while_the_user_switches)
    meta = attachments.store("notes.txt", b"a source")
    assert attachments.SourceIndex().get(meta["id"])["pages"] == 1
    assert attachments.path_of(meta["id"], meta).read_bytes() == b"a source"


def test_an_orchestration_write_waits_for_a_switch_under_way(client, token):
    """The orchestration database has locks of its own, per file; a restore copied over a live transaction."""
    from prism_lca.orchestration import portfolios

    _workspace(client, token)
    done: list[str] = []
    hold, inside = threading.Event(), threading.Event()
    switch = _started(_switch(done, hold=hold, inside=inside))
    assert inside.wait(10)
    write = _started(lambda: (portfolios.create("Range A"), done.append("store")))
    time.sleep(SETTLE_S)
    assert done == []
    hold.set()
    switch.join(10)
    write.join(10)
    assert done == ["switch", "store"]


def test_a_chat_index_read_across_a_switch_is_checked_in_the_workspace_switched_to(client, token, monkeypatch):
    """The chat store's first read in a process checks the index against the chat files and writes it back. Its
    folder was resolved before the lock; a switch in between wrote the index into the workspace that was left
    and answered with its chats."""
    from prism_lca.engine import chat_files
    from prism_lca.engine.chat_store import ChatStore

    first, second = _workspace(client, token), _workspace(client, token)
    ChatStore().create_chat("Bottle", "in the second")
    _activate(client, token, first)
    ChatStore().create_chat("Bottle", "in the first")
    left = chat_files.chats_dir()
    chat_files.forget_reconciled(left)
    written = (left / chat_files.INDEX).stat().st_mtime_ns

    needs = chat_files.needs_reconcile
    calls: list[int] = []

    def needs_and_let_the_user_switch(directory):
        if not calls:
            calls.append(1)
            _activate(client, token, second)
        return needs(directory)

    monkeypatch.setattr(chat_files, "needs_reconcile", needs_and_let_the_user_switch)
    titles = [c["title"] for c in ChatStore().list_chats("Bottle")]
    assert titles == ["in the second"]
    assert (left / chat_files.INDEX).stat().st_mtime_ns == written, "the index of the workspace left was written"


#: Modules that resolve the workspace's ``prism_meta`` folder and still take a lock of their own, with the reason
#: the gate is not needed there. Every other store's lock is a ``StoreLock``.
_LOCKS_OUTSIDE_THE_GATE = {
    "engine/chat_store.py": "_SET_ASIDE_LOCK guards the set-aside chats held in memory, no file",
    "orchestration/store.py": "a lock per database file, taken inside workspace_gate.one_workspace()",
}


def test_every_workspace_switch_goes_through_the_gate():
    """A switch made past it falls into the store operations under way."""
    import prism_lca

    root = Path(prism_lca.__file__).parent
    found = []
    for path in sorted(root.rglob("*.py")):
        if path == root / "engine" / "workspace_gate.py":
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Call) and ast.unparse(node.func).endswith("projects.set_current"):
                found.append(f"{path.relative_to(root).as_posix()}:{node.lineno}")
    assert not found, (
        "A switch made past engine/workspace_gate.py falls into the store operations under way. Switch with "
        "workspace_gate.set_current(name); wrap several switches that must look like one to the stores (to a "
        f"workspace and back) in `with workspace_gate.switching():`. At: {found}"
    )


def test_every_store_under_prism_meta_locks_inside_the_gate():
    """A store with a plain lock of its own lets a switch fall between its read and its write."""
    import prism_lca

    root = Path(prism_lca.__file__).parent
    plain: dict[str, int] = {}
    for path in sorted(root.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        resolves = any(
            isinstance(node, ast.ImportFrom) and node.module == "prism_lca.engine._store"
            and any(alias.name == "prism_meta_dir" for alias in node.names)
            for node in ast.walk(tree)
        )
        if not resolves:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and ast.unparse(node.func) in {"threading.Lock", "threading.RLock"}:
                plain.setdefault(path.relative_to(root).as_posix(), node.lineno)
    unlisted = {module: line for module, line in plain.items() if module not in _LOCKS_OUTSIDE_THE_GATE}
    assert not unlisted, (
        "a store under prism_meta takes a workspace_gate.StoreLock, not a threading lock — or is listed above with "
        f"the reason it needs none: {unlisted}"
    )
    assert set(_LOCKS_OUTSIDE_THE_GATE) <= set(plain), "a listed module takes no plain lock any more"
