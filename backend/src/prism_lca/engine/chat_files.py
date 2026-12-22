"""Where a workspace's chats live on disk: one file per chat, an index of them, and the move from one file.

All chats of a workspace used to share one JSON file, rewritten whole on every message: at a thousand chats of
real size (with their tool traces) that is 216 MB per write, about four seconds for each appended message, and
every chat of every model waits on the same lock meanwhile. Now each chat is ``prism_meta/ai_chats/<id>.json``
and ``index.json`` beside them holds, per model, the chats in their order with what a list shows of them — so
appending writes one chat and the index, and listing a model's chats reads only the index. The index also keeps
each chat's attachment ids, so finding the files no stored message names any more reads no chat at all.

Write order keeps a crash harmless: a new or changed chat's file goes first and the index after it, a deleted
chat leaves the index first and loses its file after. The worst a kill can leave is a file no index names (never
shown, overwritten if the id comes again) or an index line one write behind its file. The second matters, because
the attachment pruner and the start-up run check read the index line, not the chat: the first read of a workspace
in a process, and the first after an index write that failed or a restore, recompute the lines of chats written
since the index and drop lines whose file a backup did not catch (:func:`reconcile`).

Migration and reconciliation take the chat directory once and hand it through: both read and write many files,
the migration for seconds at a thousand chats, and a workspace switched meanwhile must not receive another
workspace's chats or index.

The old single file is read once, on the first read of a workspace that has no index yet: every chat is written
to its own file and read back, compared with what was read, and only then the index is written and the old file
renamed to ``ai_chats.migrated.json`` — kept, not deleted, in case anything in it was not carried over.
"""
from __future__ import annotations

import hashlib
import os
import re
import shutil
import uuid
from pathlib import Path
from typing import Any

from prism_lca.engine import held_files
from prism_lca.engine._store import prism_meta_dir, read_json, write_json_atomic

DIRNAME = "ai_chats"
INDEX = "index.json"
LEGACY = "ai_chats.json"
LEGACY_MOVED = "ai_chats.migrated.json"
#: Index format version, written into the index.
VERSION = 1

# A chat id becomes a file name; anything else is hashed (the same rule as engine/chat_transcripts.py).
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")


def chats_dir() -> Path:
    return prism_meta_dir() / DIRNAME


def legacy_path(directory: Path | None = None) -> Path:
    return (directory or chats_dir()).parent / LEGACY


def _chat_path(chat_id: str, directory: Path | None = None) -> Path:
    name = chat_id if _ID_RE.match(chat_id) else "x-" + hashlib.sha1(chat_id.encode("utf-8")).hexdigest()
    return (directory or chats_dir()) / f"{name}.json"


def read_chat(chat_id: str, directory: Path | None = None) -> dict | None:
    chat = read_json(_chat_path(str(chat_id), directory), default=None, on_error="empty")
    return chat if isinstance(chat, dict) else None


def write_chat(chat: dict, directory: Path | None = None) -> None:
    write_json_atomic(_chat_path(str(chat["id"]), directory), chat)


def delete_chat(chat_id: str) -> None:
    held_files.unlink(_chat_path(str(chat_id)))


def entry(chat: dict, plan_progress) -> dict:
    """The index line of a chat: what a chat list shows, and the attachment ids its messages name."""
    out = {
        "id": chat["id"],
        "title": chat.get("title") or "New chat",
        "created": chat.get("created"),
        "updated": chat.get("updated"),
        "message_count": len(chat.get("messages", [])),
        "plan": plan_progress(chat.get("plan")),
        "run": ({k: v for k, v in chat["run"].items() if k in ("state", "outcome")}
                if isinstance(chat.get("run"), dict) else None),
    }
    ids = sorted({
        str(a["id"])
        for message in chat.get("messages", []) or []
        for a in message.get("attachments") or []
        if isinstance(a, dict) and a.get("id")
    })
    if ids:
        out["attachments"] = ids
    return out


def has_index(directory: Path | None = None) -> bool:
    return ((directory or chats_dir()) / INDEX).exists()


def read_index(directory: Path | None = None) -> dict[str, list[dict]]:
    """Model name → index lines, newest chat first. An unreadable index counts as empty, like the old file did:
    chats are a convenience log, not the model."""
    raw = read_json((directory or chats_dir()) / INDEX, default={}, on_error="empty")
    models = raw.get("models") if isinstance(raw, dict) else None
    if not isinstance(models, dict):
        return {}
    return {name: [e for e in entries if isinstance(e, dict) and e.get("id")]
            for name, entries in models.items() if isinstance(entries, list)}


def write_index(models: dict[str, list[dict]], directory: Path | None = None) -> None:
    directory = directory or chats_dir()
    try:
        write_json_atomic(directory / INDEX, {"version": VERSION, "models": models})
    except BaseException:
        # The chat file this index was meant to follow may already be written: check again on the next read.
        _reconciled.discard(directory)
        raise


#: Chat directories whose index this process has checked against the chat files written after it.
_reconciled: set[Path] = set()


def needs_reconcile(directory: Path) -> bool:
    return directory not in _reconciled


def mark_reconciled(directory: Path) -> None:
    _reconciled.add(directory)


def forget_reconciled(directory: Path) -> None:
    """The directory's contents were replaced from outside the store (a restore): check them again."""
    _reconciled.discard(directory)


def reconcile(models: dict[str, list[dict]], plan_progress, directory: Path, *, every: bool = False) -> bool:
    """Bring the index lines in ``models`` in line with the chat files, in place; True if one changed.

    A kill between a chat's file and the index leaves that chat's line one write behind — a new attachment
    missing from it, a run still "running" in the file but finished in the line: the lines of chats whose file
    is not older than the index are recomputed (equal times count as newer, since a file system's clock is
    coarser than two writes). ``every`` recomputes every line, for a restored store: a backup taken while chats
    were written can hold a file older than its line, which the times cannot tell. A line whose file is missing
    goes: within one workspace the store leaves none (a new chat's file is written before its line, a deleted
    chat's line goes before its file), but a backup taken while a chat was created can hold the index without the
    file, and such a chat would be listed and never open. Files no line names stay unnamed: a chat whose creation
    never reached the index was never shown. Call under the store's lock, or on a folder no store reads yet."""
    try:
        since = (directory / INDEX).stat().st_mtime_ns
    except FileNotFoundError:
        return False
    present: set[str] = set()
    newer: set[str] = set()
    with os.scandir(directory) as found:
        for item in found:
            if item.name == INDEX or not item.name.endswith(".json"):
                continue
            try:
                stamp = item.stat().st_mtime_ns
            except FileNotFoundError:
                continue
            present.add(item.name)
            if every or stamp >= since:
                newer.add(item.name)
    changed = False
    for model, entries in models.items():
        kept: list[dict] = []
        for line in entries:
            name = _chat_path(str(line["id"]), directory).name
            if name not in present:
                changed = True
                continue
            if name in newer:
                fresh = _fresh_line(read_chat(str(line["id"]), directory), line, plan_progress)
                if fresh is not None and fresh != line:
                    line = fresh
                    changed = True
            kept.append(line)
        models[model] = kept
    return changed


def _fresh_line(chat: dict | None, line: dict, plan_progress) -> dict | None:
    """The chat's index line recomputed, or None to keep ``line``: a chat that is not the one named, or whose
    fields are not what the store writes (a backup holds whatever its folder held), keeps the line it had."""
    if chat is None or chat.get("id") != line["id"]:
        return None
    try:
        return entry(chat, plan_progress)
    except (TypeError, AttributeError, KeyError, ValueError):
        return None


def clear(directory: Path) -> None:
    """Remove a workspace's chat files, their index and an old single file beside them, so that a restored
    backup's chats take their place whole. The renamed old file of a migration stays, as it does everywhere."""
    forget_reconciled(directory)  # first: a removal that fails half-way leaves lines to check
    try:
        shutil.rmtree(directory)
    except FileNotFoundError:
        pass  # no chat files yet; anything else that keeps them in place must stop the restore
    legacy_path(directory).unlink(missing_ok=True)


class MigrationMismatch(RuntimeError):
    """A chat read back from its new file is not the chat that was written; the old file stays in place."""


def migrate(plan_progress, directory: Path) -> dict[str, list[dict]]:
    """Carry the single old file beside ``directory`` over into one file per chat in it; return the new index
    (see the module).

    Call under the store's lock, and only when there is no index yet."""
    old = legacy_path(directory)
    data: Any = read_json(old, default={}, on_error="empty") if old.exists() else {}
    models: dict[str, list[dict]] = {}
    written: list[dict] = []
    seen: set[str] = set()
    for database, chats in (data.items() if isinstance(data, dict) else []):
        entries: list[dict] = []
        for chat in chats if isinstance(chats, list) else []:
            if not isinstance(chat, dict) or not chat.get("id"):
                continue
            if str(chat["id"]) in seen:
                # Ids are unique by construction; two the same would share one file, so the later one gets a
                # new id rather than overwrite the other.
                chat = {**chat, "id": uuid.uuid4().hex[:12]}
            seen.add(str(chat["id"]))
            write_chat(chat, directory)
            written.append(chat)
            entries.append(entry(chat, plan_progress))
        models[str(database)] = entries
    for chat in written:
        if read_chat(str(chat["id"]), directory) != chat:
            raise MigrationMismatch(f"chat {chat['id']} did not read back as written")
    write_index(models, directory)
    if old.exists():
        old.replace(old.with_name(LEGACY_MOVED))
    return models
