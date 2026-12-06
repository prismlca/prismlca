"""Chats as one file each with an index (engine/chat_files.py): the store reads and writes only what a call
touches, and the single old file is carried over losslessly on first read."""
from __future__ import annotations

import pytest

from prism_lca.engine import chat_files
from prism_lca.engine._store import read_json, write_json_atomic
from prism_lca.engine.chat_store import ChatStore


def _chat(chat_id: str, *, messages: int = 2, attachment: str | None = None) -> dict:
    msgs = []
    for i in range(messages):
        m = {"role": "user" if i % 2 == 0 else "assistant", "content": f"turn {i} – Ümlaut ✓", "ts": "2026-11-28T18:00:00"}
        if attachment and i == 0:
            m["attachments"] = [{"id": attachment, "name": "notes.pdf"}]
        msgs.append(m)
    return {
        "id": chat_id,
        "title": f"Chat {chat_id}",
        "created": "2026-11-28T18:00:00",
        "updated": "2026-11-28T18:05:00",
        "messages": msgs,
        "plan": {"steps": [{"text": "Model the bottle", "done": True}, {"text": "Check", "done": False}]},
        "run": {"state": "done", "outcome": "finished", "endedAt": "2026-11-28T18:05:00"},
        "unknown_field_kept": {"nested": [1, 2, 3]},
    }


def test_the_old_single_file_is_carried_over_losslessly_on_first_read(project: str) -> None:
    old = {
        "bottle": [_chat("a1", attachment="att1"), _chat("a2", messages=5)],
        "can": [_chat("b1", messages=0)],
        "empty model": [],
    }
    write_json_atomic(chat_files.legacy_path(), old)
    store = ChatStore()

    assert [c["id"] for c in store.list_chats("bottle")] == ["a1", "a2"]  # the order of the old file
    for model, chats in old.items():
        for chat in chats:
            assert store.get_chat(model, chat["id"]) == chat
    summary = store.list_chats("bottle")[1]
    assert summary["message_count"] == 5 and summary["title"] == "Chat a2"
    assert summary["run"] == {"state": "done", "outcome": "finished"}
    assert "attachments" not in summary  # the index keeps them for the pruner, a list does not show them
    assert store.attachment_ids() == {"att1"}

    assert not chat_files.legacy_path().exists()
    kept = chat_files.legacy_path().with_name(chat_files.LEGACY_MOVED)
    assert read_json(kept, default=None) == old  # renamed, not deleted


def test_a_chat_that_does_not_read_back_leaves_the_old_file_in_place(project: str, monkeypatch) -> None:
    old = {"bottle": [_chat("a1"), _chat("a2")]}
    write_json_atomic(chat_files.legacy_path(), old)
    real = chat_files.read_chat
    monkeypatch.setattr(chat_files, "read_chat", lambda cid, *at: {**real(cid, *at), "title": "garbled"})

    with pytest.raises(chat_files.MigrationMismatch):
        ChatStore().list_chats("bottle")
    assert chat_files.legacy_path().exists()
    assert not chat_files.has_index()

    monkeypatch.setattr(chat_files, "read_chat", real)
    assert [c["id"] for c in ChatStore().list_chats("bottle")] == ["a1", "a2"]  # the next read tries again


def test_two_chats_with_one_id_both_survive_the_move(project: str) -> None:
    write_json_atomic(chat_files.legacy_path(), {"bottle": [_chat("same")], "can": [_chat("same", messages=3)]})
    store = ChatStore()
    (bottle,) = store.list_chats("bottle")
    (can,) = store.list_chats("can")
    assert bottle["id"] == "same" and can["id"] != "same"
    assert store.get_chat("can", can["id"])["messages"] == _chat("same", messages=3)["messages"]


def test_appending_reads_and_writes_only_its_own_chat(project: str, monkeypatch) -> None:
    store = ChatStore()
    chats = [store.create_chat("bottle", f"c{i}") for i in range(30)]
    target = chats[7]["id"]
    before = {c["id"]: chat_files._chat_path(c["id"]).stat().st_mtime_ns for c in chats}

    reads: list[str] = []
    writes: list[str] = []
    real_read, real_write = chat_files.read_chat, chat_files.write_chat
    monkeypatch.setattr(chat_files, "read_chat", lambda cid: reads.append(cid) or real_read(cid))
    monkeypatch.setattr(chat_files, "write_chat", lambda chat: writes.append(chat["id"]) or real_write(chat))
    store.append_messages("bottle", target, [{"role": "user", "content": "hello"}])

    assert reads == [target] and writes == [target]
    after = {c["id"]: chat_files._chat_path(c["id"]).stat().st_mtime_ns for c in chats}
    assert {cid for cid in before if before[cid] != after[cid]} <= {target}
    line = next(e for e in store.list_chats("bottle") if e["id"] == target)
    assert line["message_count"] == 1


def test_delete_rename_and_removal_keep_files_and_index_in_step(project: str) -> None:
    store = ChatStore()
    a = store.create_chat("bottle", "a")
    b = store.create_chat("bottle", "b")
    store.append_messages("bottle", a["id"], [{"role": "user", "content": "see file",
                                               "attachments": [{"id": "att9", "name": "x.pdf"}]}])
    assert store.attachment_ids() == {"att9"}

    store.delete_chat("can", a["id"])  # the wrong model: nothing happens
    assert chat_files._chat_path(a["id"]).exists()
    store.delete_chat("bottle", a["id"])
    assert not chat_files._chat_path(a["id"]).exists()
    assert [c["id"] for c in store.list_chats("bottle")] == [b["id"]]
    assert store.attachment_ids() == set()

    store.rename_database("bottle", "glass bottle")
    assert store.get_chat("glass bottle", b["id"])["title"] == "b"
    assert store.get_chat("bottle", b["id"]) is None
    store.remove_database("glass bottle")
    assert not chat_files._chat_path(b["id"]).exists()
    assert store.list_chats("glass bottle") == []


def test_an_odd_chat_id_becomes_a_safe_file_name(project: str) -> None:
    path = chat_files._chat_path("../../etc/passwd")
    assert path.parent == chat_files.chats_dir()
    assert path.name.startswith("x-")


_SEE_FILE = {"role": "user", "content": "see file", "attachments": [{"id": "att7", "name": "x.pdf"}]}


def test_a_kill_between_a_chat_and_its_index_line_is_caught_up_on_the_next_start(project: str, monkeypatch) -> None:
    store = ChatStore()
    chat = store.create_chat("bottle", "a")
    store.create_chat("bottle", "b")
    # What a message and a run start write to the chat's file; the kill comes before the index line.
    stored = chat_files.read_chat(chat["id"])
    stored["messages"].append({**_SEE_FILE, "ts": "2026-11-28T18:00:00"})
    stored["run"] = {"state": "running"}
    chat_files.write_chat(stored)

    monkeypatch.setattr(chat_files, "_reconciled", set())  # the next process
    restarted = ChatStore()
    assert restarted.attachment_ids() == {"att7"}  # the pruner keeps the file the message names
    assert restarted.mark_interrupted() == [{"database": "bottle", "id": chat["id"]}]
    line = next(c for c in restarted.list_chats("bottle") if c["id"] == chat["id"])
    assert line["message_count"] == 1 and line["run"] == {"state": "interrupted", "outcome": "interrupted"}


def test_an_index_write_that_failed_is_caught_up_on_the_next_read(project: str, monkeypatch) -> None:
    store = ChatStore()
    chat = store.create_chat("bottle", "a")
    real = chat_files.write_json_atomic

    def full_disk(path, data, **kw):
        if path.name == chat_files.INDEX:
            raise OSError("No space left on device")
        real(path, data, **kw)

    monkeypatch.setattr(chat_files, "write_json_atomic", full_disk)
    with pytest.raises(OSError):
        store.append_messages("bottle", chat["id"], [_SEE_FILE])
    monkeypatch.setattr(chat_files, "write_json_atomic", real)

    assert store.attachment_ids() == {"att7"}
    assert store.list_chats("bottle")[0]["message_count"] == 1


def test_a_chat_file_no_index_line_names_stays_unnamed(project: str, monkeypatch) -> None:
    store = ChatStore()
    a = store.create_chat("bottle", "a")
    chat_files.write_chat(_chat("orphan1"))  # created, killed before the index named it
    index = chat_files.chats_dir() / chat_files.INDEX
    before = index.stat().st_mtime_ns

    monkeypatch.setattr(chat_files, "_reconciled", set())
    assert [c["id"] for c in ChatStore().list_chats("bottle")] == [a["id"]]
    assert index.stat().st_mtime_ns == before  # nothing behind its file, so the index is not rewritten


def test_a_workspace_switch_during_the_move_leaves_the_other_workspace_alone(project: str, tmp_path, monkeypatch) -> None:
    write_json_atomic(chat_files.legacy_path(), {"bottle": [_chat("a1"), _chat("a2")]})
    here = chat_files.chats_dir()
    elsewhere = tmp_path / "other workspace" / "prism_meta" / chat_files.DIRNAME
    real = chat_files.write_json_atomic

    def switched_after_the_first_write(path, data, **kw):
        real(path, data, **kw)
        monkeypatch.setattr(chat_files, "chats_dir", lambda: elsewhere)

    monkeypatch.setattr(chat_files, "write_json_atomic", switched_after_the_first_write)
    assert [c["id"] for c in ChatStore().list_chats("bottle")] == ["a1", "a2"]
    assert not elsewhere.parent.parent.exists()  # nothing of this workspace's chats landed in the other one
    assert {p.name for p in here.iterdir()} == {"a1.json", "a2.json", chat_files.INDEX}


def test_a_backup_from_before_one_file_per_chat_restored_over_a_workspace_brings_its_chats(
    client, token, project: str, tmp_path
) -> None:
    write_json_atomic(chat_files.legacy_path(), {"bottle": [_chat("old1")]})
    path = client.post("/api/v1/system/backup", json={"directory": str(tmp_path)}, headers=token).json()["path"]
    store = ChatStore()
    assert [c["id"] for c in store.list_chats("bottle")] == ["old1"]  # carried over here meanwhile
    later = store.create_chat("bottle", "later")

    r = client.post("/api/v1/projects/restore", json={"path": path, "project_name": project, "overwrite": True},
                    headers=token)
    assert r.status_code == 200, r.text
    assert [c["id"] for c in ChatStore().list_chats("bottle")] == ["old1"]  # the backup's chats, not the later one
    assert not chat_files._chat_path(later["id"]).exists()


def test_a_line_whose_chat_file_a_backup_missed_is_dropped(project: str, monkeypatch) -> None:
    store = ChatStore()
    kept = store.create_chat("bottle", "kept")
    missed = store.create_chat("bottle", "created while the backup ran")
    chat_files._chat_path(missed["id"]).unlink()  # the archive caught the index, not the file

    monkeypatch.setattr(chat_files, "_reconciled", set())  # the restored workspace's first read
    assert [c["id"] for c in ChatStore().list_chats("bottle")] == [kept["id"]]  # listed, it would never open
    assert [e["id"] for e in chat_files.read_index()["bottle"]] == [kept["id"]]


def test_the_restore_keeps_chat_writes_out_and_stops_when_the_old_chats_cannot_go(
    client, token, project: str, tmp_path, monkeypatch
) -> None:
    import shutil
    import threading

    from prism_lca.engine import maintenance

    ChatStore().create_chat("bottle", "in the backup")
    path = client.post("/api/v1/system/backup", json={"directory": str(tmp_path)}, headers=token).json()["path"]
    written_while_copying: list[bool] = []
    writes: list[threading.Thread] = []
    real_copytree = shutil.copytree

    def copytree(*a, **kw):
        if not writes:  # the first call is the copy of the workspace folder; the rest are its subfolders
            done = threading.Event()

            def write() -> None:
                ChatStore().create_chat("bottle", "written during the restore")
                done.set()

            writes.append(threading.Thread(target=write, daemon=True))
            writes[0].start()
            written_while_copying.append(done.wait(0.3))
        return real_copytree(*a, **kw)

    monkeypatch.setattr(maintenance.shutil, "copytree", copytree)
    body = {"path": path, "project_name": project, "overwrite": True}
    assert client.post("/api/v1/projects/restore", json=body, headers=token).status_code == 200
    writes[0].join(30)
    assert written_while_copying == [False]  # the chat write waited for the copy (engine/workspace_gate.py)
    assert {c["title"] for c in ChatStore().list_chats("bottle")} == {"in the backup", "written during the restore"}

    def locked_folder(*a, **kw):
        raise PermissionError("in use")

    monkeypatch.setattr(chat_files.shutil, "rmtree", locked_folder)
    with pytest.raises(PermissionError):  # not a success that keeps showing the old chats
        client.post("/api/v1/projects/restore", json=body, headers=token)


def test_a_restored_chat_store_is_rebuilt_from_its_files_before_it_is_used(project: str) -> None:
    from prism_lca.engine.chat_store import repair_restored

    store = ChatStore()
    running = store.create_chat("bottle", "archived while its run ended")
    store.set_run("bottle", running["id"], {"state": "running"})
    gone = store.create_chat("bottle", "created while the backup ran")
    # As a backup may hold them: the file from before the run ended, the index from after, one file missing.
    index = chat_files.read_index()
    index["bottle"] = [{**line, "run": {"state": "done", "outcome": "finished"}} if line["id"] == running["id"]
                       else line for line in index["bottle"]]
    chat_files.write_index(index)
    chat_files._chat_path(gone["id"]).unlink()

    repair_restored(chat_files.chats_dir())
    (line,) = chat_files.read_index()["bottle"]
    assert line["id"] == running["id"] and line["run"] == {"state": "running"}
    assert ChatStore().mark_interrupted() == [{"database": "bottle", "id": running["id"]}]


def test_a_malformed_chat_in_a_backup_keeps_its_line_and_does_not_stop_the_restore(project: str) -> None:
    from prism_lca.engine.chat_store import repair_restored

    store = ChatStore()
    odd = store.create_chat("bottle", "odd")
    fine = store.create_chat("bottle", "fine")
    write_json_atomic(chat_files._chat_path(odd["id"]), {"id": odd["id"], "messages": None})
    write_json_atomic(chat_files._chat_path(fine["id"]), {"id": fine["id"], "messages": [None]})

    repair_restored(chat_files.chats_dir())  # no exception: the model data of the backup is not held hostage
    assert [e["id"] for e in chat_files.read_index()["bottle"]] == [fine["id"], odd["id"]]
