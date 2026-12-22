"""The tool transcript of a chat's last turn, on disk — so it survives Stop, an error and a restart.

Until now the transcript lived only in a Map in the Electron main process (``agent.ts``, eight
entries), and a restart or an eviction made the next turn answer "from memory": rebuilt from prose,
16.5k instead of 123k tokens of context (V18). One file per chat, ``prism_meta/ai_transcripts/
<chat_id>.json``, next to ``ai_chats.json``. Chat ids are uuid4 hex and unique across models, so the
file is keyed by the chat alone and a model rename needs nothing here.

The content is opaque to the backend (``turn_id``, ``history_after``, ``messages`` — the model's
messages with every open call already closed by main — and ``inspected`` and ``scored``, the datasets
the chat has opened and the indicators it has scored so far, which the next turn starts from). What this
module does own is the size:

- one file may not exceed ``MAX_FILE_BYTES``; a bigger one is refused, never cut — JSON cut at a
  character position is not a shorter transcript, it is a broken one. Main budgets below this and
  drops whole rounds itself;
- the folder may not exceed ``MAX_FOLDER_BYTES`` per project; the oldest files by mtime go first,
  never the one just written. A transcript is a cache with a fallback (rebuild from prose), so losing
  an old chat's one costs a cold start, not data.

Transcripts are never exported in a bundle: they ARE tool results.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from prism_lca.engine import held_files
from prism_lca.engine._store import now_iso, prism_meta_dir
from prism_lca.engine.workspace_gate import StoreLock

DIRNAME = "ai_transcripts"
#: Per file. Main's own byte budget (agent.ts) has to stay below this, or every write is refused.
MAX_FILE_BYTES = 6 * 1024 * 1024
#: Per project, over the whole folder.
MAX_FOLDER_BYTES = 60 * 1024 * 1024

# A chat id becomes a file name — nothing that could climb out of the folder.
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")

#: A store lock: no workspace switch falls inside one (engine/workspace_gate.py).
_lock = StoreLock("chat_transcripts")


class TranscriptTooLarge(ValueError):
    def __init__(self, size: int) -> None:
        super().__init__(f"Transcript is {size} bytes; at most {MAX_FILE_BYTES} are stored.")
        self.size = size


def transcript_dir() -> Path:
    return prism_meta_dir() / DIRNAME


def _path(chat_id: str) -> Path | None:
    if not isinstance(chat_id, str) or not _ID_RE.match(chat_id):
        return None
    return transcript_dir() / f"{chat_id}.json"


def save(chat_id: str, turn_id: str, history_after: list, messages: list,
         inspected: list | None = None, scored: list | None = None) -> int:
    """Write one chat's transcript atomically and return its size in bytes.

    ``inspected`` and ``scored`` are stored only when given: a file without one tells main that the
    record was not kept, which is not the same as an empty one.

    Raises ``TranscriptTooLarge`` over ``MAX_FILE_BYTES`` (the old file stays), ``ValueError`` for an
    id that cannot be a file name.
    """
    path = _path(chat_id)
    if path is None:
        raise ValueError(f"Not a chat id: {chat_id!r}")
    doc: dict[str, Any] = {"turn_id": turn_id, "history_after": history_after, "messages": messages}
    if inspected is not None:
        doc["inspected"] = inspected
    if scored is not None:
        doc["scored"] = scored
    doc["saved"] = now_iso()
    # Compact on purpose: unlike ai_chats.json nobody reads this by hand, and indentation would eat
    # a noticeable share of the budget on a deep message tree.
    raw = json.dumps(doc, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_FILE_BYTES:
        raise TranscriptTooLarge(len(raw))
    _write(path, raw)
    return len(raw)


def _write(path: Path, raw: bytes) -> None:
    with _lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + ".tmp")
        tmp.write_bytes(raw)
        held_files.replace(tmp, path)
        _enforce_folder_cap(keep=path)


def read_raw(chat_id: str) -> bytes | None:
    """The stored file byte for byte, or None when there is none — what a set-aside chat keeps
    (``engine/model_aside.py``); bytes rather than parsed JSON, which would take several times the memory.
    A file the system refuses to open raises: the chat would be set aside without its transcript."""
    path = _path(chat_id)
    if path is None:
        return None
    try:
        return held_files.read_bytes(path)
    except PermissionError:
        raise
    except OSError:
        return None


def write_raw(chat_id: str, raw: bytes) -> None:
    """Put back what :func:`read_raw` returned, under the same per-file and per-folder caps as :func:`save`."""
    path = _path(chat_id)
    if path is not None and len(raw) <= MAX_FILE_BYTES:
        _write(path, raw)


def load(chat_id: str) -> Any | None:
    """The stored transcript, or None when there is none (or it cannot be read — a half-written file
    from a hard kill is the same as no file: main rebuilds from prose). A file the system refuses to
    open is there and intact, so that raises."""
    path = _path(chat_id)
    if path is None:
        return None
    try:
        return json.loads(held_files.read_text(path))
    except PermissionError:
        raise
    except (OSError, json.JSONDecodeError):
        return None


def delete(chat_id: str) -> None:
    """Idempotent: no file, nothing to do."""
    path = _path(chat_id)
    if path is None:
        return
    with _lock:
        held_files.unlink(path)


def delete_many(chat_ids: list[str]) -> None:
    for cid in chat_ids:
        delete(cid)


def _enforce_folder_cap(keep: Path) -> None:
    """Oldest first until the folder fits; the file just written is never a candidate."""
    folder = keep.parent
    files: list[tuple[float, int, Path]] = []
    total = 0
    for p in folder.glob("*.json"):
        try:
            st = p.stat()
        except OSError:
            continue  # deleted under us
        total += st.st_size
        if p != keep:
            files.append((st.st_mtime, st.st_size, p))
    if total <= MAX_FOLDER_BYTES:
        return
    files.sort(key=lambda f: f[0])
    for _mtime, size, p in files:
        if total <= MAX_FOLDER_BYTES:
            break
        held_files.unlink(p)
        total -= size
