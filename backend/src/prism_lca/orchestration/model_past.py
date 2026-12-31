"""What a batch model brings along from before the chat its worker sits in, for the reviewer of that model.

A chat knows only its own turns. A follower's model is a copy whose datasets the original's worker chose and read, and
a work order opens a new chat on a model another chat built. A reviewer told only what happened in the present chat is
told something false about both: that nobody opened datasets which were read, and that the run's settings are this
model's own choices.

**The datasets opened** (:func:`opened`). Each attempt keeps, as it ends, which datasets its chat had opened by then
(``attempt.opened``), read from the chat's transcript: transcripts are a cache whose oldest files go first
(engine/chat_transcripts.py), and a family's followers may be built or changed long after its pilots. A model's record
is what all attempts on it opened, and what the model it was copied from had by then, and so on back. ``whole`` says whether
that record can show that a dataset was **not** opened: only when every attempt in it kept its list. A model built
before the lists were kept has none, and then nobody may be told that a dataset was never looked at.

**The settings it was built under** (:func:`built_under`): the profile and rule revisions a maintained model's
dependency vector names, not those of the run that maintains it.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from prism_lca import _log
from prism_lca.engine import chat_transcripts
from prism_lca.orchestration import store


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


# -- the datasets opened ---------------------------------------------------------------------------------------------
def of_transcript(chat_id: str | None) -> tuple[str | None, list[dict]] | None:
    """The turn a chat's transcript ends with and the datasets the chat had opened by then, those of other databases
    than its own model; None when the chat has no transcript, or one without that list."""
    try:
        t = chat_transcripts.load(chat_id) if chat_id else None
    except OSError as exc:
        _log.swallowed(exc, "model_past.of_transcript")
        return None
    if not isinstance(t, dict) or not isinstance(t.get("inspected"), list):
        return None
    # Without a database it is one of the chat's own model: no background dataset, and its code means nothing in a copy.
    return t.get("turn_id"), [{"database": str(d["database"]), "code": str(d["code"])} for d in t["inspected"]
                              if isinstance(d, dict) and d.get("database") and d.get("code")]


def read_by(attempt_id: str) -> tuple[str | None, list[dict]] | None:
    """:func:`of_transcript` of the attempt's chat."""
    with store.reading() as conn:
        row = conn.execute("SELECT t.chat_id FROM attempt a JOIN task t ON t.id = a.task_id WHERE a.id = ?",
                           (attempt_id,)).fetchone() if conn else None
    return of_transcript(row["chat_id"]) if row else None


def keep_opened(conn: sqlite3.Connection, attempt_id: str, turn_id: str,
                read: tuple[str | None, list[dict]] | None) -> None:
    """Keep what the ending attempt's chat had opened (``read``: :func:`of_transcript`): the whole list only when the
    transcript is this attempt's, not one an earlier turn left."""
    if read is not None:
        conn.execute("UPDATE attempt SET opened = ? WHERE id = ?",
                     (json.dumps({"datasets": read[1], "whole": read[0] == turn_id}), attempt_id))


def opened(task_id: str) -> dict:
    """The datasets opened by those who built the task's model before: ``{datasets: [{database, code}], whole}``."""
    with store.reading() as conn:
        rows, whole = ([], True) if conn is None else _attempts(conn, task_id)
    found: dict[tuple[str, str], None] = {}
    for r in rows:
        kept = _load(r["opened"])
        if kept is None and r["state"] == "ended" and (read := of_transcript(r["chat_id"])):
            # It ended before the lists were kept; its chat's transcript is still there.
            kept = {"datasets": read[1], "whole": read[0] == r["turn_id"]}
        # A list a later attempt of the same chat kept does not stand in for a missing one: the transcript may have
        # gone in between, and the later list then holds only its own reads.
        whole = whole and bool(kept and kept["whole"])
        found.update({(d["database"], d["code"]): None for d in (kept or {"datasets": []})["datasets"]})
    return {"datasets": [{"database": db, "code": code} for db, code in found], "whole": whole}


def _attempts(conn: sqlite3.Connection, task_id: str) -> tuple[list[sqlite3.Row], bool]:
    """The attempts whose reads stand behind the task's model, and whether these are all: those on the model itself,
    and those on each model it was copied from, up to the copy. What a pilot's later upkeep read, its copy never saw.
    The running attempt is not among them: its chat knows itself what it opened."""
    task = conn.execute("SELECT binding_id FROM task WHERE id = ?", (task_id,)).fetchone()
    binding, until, seen, rows, whole = task["binding_id"] if task else None, None, set(), [], True
    while binding and binding not in seen:
        seen.add(binding)
        for r in conn.execute(
                "SELECT a.turn_id, a.state, a.opened, a.started_at, a.ended_at, t.chat_id FROM attempt a "
                "JOIN task t ON t.id = a.task_id WHERE t.binding_id = ? ORDER BY a.started_at, a.n", (binding,)):
            if until is None:
                if r["state"] != "running":
                    rows.append(r)
            elif r["started_at"] <= until:
                if r["ended_at"] and r["ended_at"] <= until:
                    rows.append(r)
                else:
                    whole = False  # under way while it was copied: which of its reads came before is not known
        row = conn.execute("SELECT cloned_from FROM binding WHERE id = ?", (binding,)).fetchone()
        origin = (_load(row["cloned_from"]) if row else None) or {}
        binding = origin.get("binding_id")
        if binding:
            copied = origin.get("copied_at")
            if copied is None:
                return rows, False  # copied before the moment was kept
            until = min(until, copied) if until else copied
    return rows, whole


# -- the settings it was built under ---------------------------------------------------------------------------------
def built_under(conn: sqlite3.Connection, binding_id: str | None) -> dict | None:
    """The profile and the fixed rules a maintained model was built under, ``{profile, rules}`` as the briefing carries
    the run's own; None when its record does not name them."""
    row = conn.execute("SELECT dependency FROM binding WHERE id = ?", (binding_id,)).fetchone() if binding_id else None
    dep = (_load(row["dependency"]) if row else None) or {}
    profile = conn.execute("SELECT body FROM profile_revision WHERE id = ?", (dep.get("profile_revision"),)).fetchone()
    if profile is None:
        return None
    rules = conn.execute("SELECT rules FROM rule_revision WHERE id = ?", (dep.get("rule_revision"),)).fetchone()
    # Imported here: runs imports this module, and profile.py reaches runs through bindings.py.
    from prism_lca.orchestration.profile import indicators

    body = json.loads(profile["body"])
    return {"profile": {**body, "methods": indicators(body)}, "rules": _load(rules["rules"]) if rules else []}
