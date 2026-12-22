"""Our files while something else has them open (``engine/held_files.py``).

Windows refuses a replace or an open that meets another handle; Linux never does. The refusals are therefore
imitated for every system, and the real thing is checked where it exists: on Windows with a file held open, and
everywhere with a thread that saves while another reads.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import warnings
from pathlib import Path

import pytest

from prism_lca.engine import chat_transcripts, held_files
from prism_lca.engine._store import read_json, write_json_atomic


@pytest.fixture
def pauses(monkeypatch) -> list[float]:
    """The pauses made, without waiting for them."""
    made: list[float] = []
    monkeypatch.setattr(held_files.time, "sleep", made.append)
    return made


def _refuse(monkeypatch, owner, name: str, times: int | None) -> None:
    """Let ``owner.name`` be refused ``times`` times (None: always) as Windows refuses a file in use."""
    real = getattr(owner, name)
    left = [times]

    def refused(*args, **kwargs):
        if left[0] is None or left[0] > 0:
            if left[0] is not None:
                left[0] -= 1
            raise PermissionError(13, "The process cannot access the file because it is being used")
        return real(*args, **kwargs)

    monkeypatch.setattr(owner, name, refused)


class TestRefusedForAMoment:
    def test_a_read_gets_the_content(self, tmp_path: Path, monkeypatch, pauses):
        path = tmp_path / "views.json"
        write_json_atomic(path, {"a": 1})
        _refuse(monkeypatch, Path, "read_text", 3)
        assert read_json(path, default={}, on_error="empty_io") == {"a": 1}
        assert len(pauses) == 3

    def test_a_save_goes_through(self, tmp_path: Path, monkeypatch, pauses):
        path = tmp_path / "views.json"
        write_json_atomic(path, {"a": 1})
        _refuse(monkeypatch, held_files.os, "replace", 3)
        write_json_atomic(path, {"a": 2})
        assert json.loads(path.read_text(encoding="utf-8")) == {"a": 2}
        assert len(pauses) == 3

    def test_a_missing_file_is_answered_at_once(self, tmp_path: Path, pauses):
        assert read_json(tmp_path / "none.json", default={"d": 1}) == {"d": 1}
        held_files.unlink(tmp_path / "none.json")
        assert pauses == []


class TestRefusedForGood:
    @pytest.mark.parametrize("policy", ["propagate", "empty", "empty_io"])
    def test_a_read_raises_under_every_policy(self, tmp_path: Path, monkeypatch, pauses, policy):
        path = tmp_path / "views.json"
        write_json_atomic(path, {"a": 1})
        _refuse(monkeypatch, Path, "read_text", None)
        with pytest.raises(PermissionError):
            read_json(path, default={}, on_error=policy)
        assert len(pauses) == len(held_files.PAUSES_S)

    def test_a_save_raises_and_leaves_the_file(self, tmp_path: Path, monkeypatch, pauses):
        path = tmp_path / "views.json"
        write_json_atomic(path, {"a": 1})
        _refuse(monkeypatch, held_files.os, "replace", None)
        with pytest.raises(PermissionError):
            write_json_atomic(path, {"a": 2})
        assert json.loads(path.read_text(encoding="utf-8")) == {"a": 1}

    def test_a_transcript_is_not_taken_for_missing(self, project, monkeypatch, pauses):
        chat_transcripts.save("held", "t1", [], [])
        with monkeypatch.context() as refusing:
            _refuse(refusing, Path, "read_text", None)
            _refuse(refusing, Path, "read_bytes", None)
            with pytest.raises(PermissionError):
                chat_transcripts.load("held")
            with pytest.raises(PermissionError):
                chat_transcripts.read_raw("held")
        assert chat_transcripts.load("held")["turn_id"] == "t1"

    def test_an_old_study_file_is_not_archived_as_unreadable(self, tmp_path: Path, monkeypatch, pauses):
        """A study file of the old naming that cannot be opened right now waits for the next run."""
        from prism_lca.engine.study import _safe, migrate_legacy_files

        legacy = tmp_path / f"{_safe('Model A')}.json"
        write_json_atomic(legacy, {"goal": "g"})
        with monkeypatch.context() as refusing:
            _refuse(refusing, Path, "read_text", None)
            out = migrate_legacy_files(["Model A"], tmp_path)
        assert (out["failed"], out["archived"]) == (1, 0)
        assert legacy.exists()
        assert migrate_legacy_files(["Model A"], tmp_path)["moved"] == 1


    def test_an_old_study_file_is_not_answered_as_an_empty_study(self, project, monkeypatch, pauses):
        from prism_lca.engine._store import prism_meta_dir
        from prism_lca.engine.bootstrap import get_bd
        from prism_lca.engine.study import StudyMetaStore, legacy_file_name
        from prism_lca.errors import PrismError

        get_bd().Database("Model A").write({})
        legacy = prism_meta_dir() / "studies" / legacy_file_name("Model A")
        write_json_atomic(legacy, {"goal": "g"})
        store = StudyMetaStore()
        with monkeypatch.context() as refusing:
            _refuse(refusing, Path, "read_text", None)
            for step in (lambda: store.get("Model A"), lambda: store.update("Model A", {"scope": "s"})):
                with pytest.raises(PrismError) as refused:
                    step()
                assert refused.value.code == "study_migration_failed"
        assert store.update("Model A", {"scope": "s"})["goal"] == "g"

    def test_the_parameter_window_marker_stays_for_the_next_start(self, project, monkeypatch, pauses):
        from prism_lca.engine import param_window

        write_json_atomic(param_window.path(), {"version": 1, "pid": 1, "frames": []})
        with monkeypatch.context() as refusing:
            _refuse(refusing, Path, "read_text", None)
            assert param_window.recover() is None
            assert param_window.unresolved("Model A") is not None
        assert param_window.path().exists()
        held_files.unlink(param_window.path())

    def test_the_embedding_ledger_is_not_started_afresh(self, tmp_path: Path, monkeypatch, pauses):
        from prism_lca.search import embedding_usage

        ledger = tmp_path / "embedding-usage.json"
        monkeypatch.setattr(embedding_usage, "_file", lambda: ledger)
        embedding_usage.record("m", 10)
        before = ledger.read_bytes()
        with monkeypatch.context() as refusing:
            _refuse(refusing, Path, "read_text", None)
            embedding_usage.record("m", 5)
            assert embedding_usage.snapshot() == {}
        assert ledger.read_bytes() == before


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace an open file")
def test_windows_refuses_a_replace_until_the_reader_is_done(tmp_path: Path):
    path = tmp_path / "views.json"
    write_json_atomic(path, {"a": 1})
    other = tmp_path / "other.json"
    other.write_text("{}", encoding="utf-8")
    reader = path.open(encoding="utf-8")
    try:
        with pytest.raises(PermissionError):
            os.replace(other, path)  # the refusal this module exists for
        closing = threading.Timer(0.15, reader.close)
        closing.start()
        write_json_atomic(path, {"a": 2})
        closing.join()
    finally:
        reader.close()
    assert read_json(path, default={}) == {"a": 2}


def test_a_reader_beside_a_saving_thread_always_sees_a_whole_file(tmp_path: Path, monkeypatch):
    """One thread saves without a pause, one reads without the store's lock. No read may come back empty and
    no save may fail. On Windows the run reports how often the system refused a step."""
    path = tmp_path / "views.json"
    filler = "x" * 20_000
    write_json_atomic(path, {"n": 0, "filler": filler})
    refusals: list[float] = []
    real_sleep = time.sleep
    monkeypatch.setattr(held_files.time, "sleep", lambda s: (refusals.append(s), real_sleep(s)))
    failed: list[BaseException] = []
    saves = 300
    done = threading.Event()

    def save() -> None:
        try:
            for n in range(1, saves + 1):
                write_json_atomic(path, {"n": n, "filler": filler})
        except BaseException as exc:  # noqa: BLE001 - reported by the test's own thread
            failed.append(exc)
        finally:
            done.set()

    writer = threading.Thread(target=save)
    writer.start()
    reads, last = 0, 0
    try:
        while not done.is_set():
            data = read_json(path, default={}, on_error="empty_io")
            assert data.get("n", -1) >= last, f"read {reads} came back as {str(data)[:60]}"
            last = data["n"]
            reads += 1
    finally:
        writer.join()
    assert not failed, f"a save failed: {failed[0]!r}"
    assert read_json(path, default={})["n"] == saves
    if sys.platform == "win32":
        warnings.warn(f"{len(refusals)} refused steps in {saves} saves and {reads} reads", stacklevel=1)
