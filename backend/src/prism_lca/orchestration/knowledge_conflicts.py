"""Contradictions in the knowledge base, as the workers of a knowledge re-check name them: which entry collides with
which other entry, profile setting or fixed rule, for a person to resolve.

A re-check's worker cannot change the knowledge base. Where it answers an entry "unclear" because the entry
contradicts something else that holds, it names that (``conflicts_with``), and the pair is marked here: one row per
model, entry and counterpart, each with the model's reason. Several models that name the same pair, from either side,
make one contradiction (:func:`listing`). A marking is no knowledge entry, changes none and stops nothing.

**An entry a model reported stays back from that model while a contradiction of it is open**
(knowledge_seen.py ``OPEN``): asked again it would answer the same, and be paid for again. Other models still get it.
What ends a contradiction:

- *either side changed*: an entry of the pair was corrected or withdrawn (:func:`entry_moved`), the profile setting or
  the rule reads otherwise now (:func:`settings_moved`). Also a change of the counterpart alone, which leaves the
  reported entry at the version the model answered for, hands it to the model again.
- *a person says that both hold*, with a note on how they go together (:func:`settle`). The note goes with either entry
  to every worker a later re-check hands one of them (:func:`notes`), while both read as they did.
- *the model answered otherwise* under new product data or in another family, for which the entry was open again.

A model put back from its backup keeps what it reported: the contradiction is one of the knowledge base, which the
backup does not change, and asking the restored model again would pay for the same answer.

"unclear" without a counterpart (data are missing, the entry is ambiguous) marks nothing, and the entry stays open.
"""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import cited_datasets, store
from prism_lca.orchestration.basis import LABELS, RUN_ONLY
from prism_lca.orchestration.profile_format import filled

#: Counterparts one answer may name.
MAX_NAMED = 10
#: Models a contradiction lists with their reasons; ``model_count`` counts every one.
MODELS_SHOWN = 20
MAX_NOTE = 1000

_ENTRY = re.compile(r"^(K-\d{4,})\b", re.IGNORECASE)
_RULE = re.compile(r"^(?:fixed\s+)?rule\W*(R\d+)\b|^(R\d+)\b", re.IGNORECASE)
_PROFILE = re.compile(r"^profile\W+(.+)$", re.IGNORECASE)

#: Boundaries without distribution, as JSON.
_AT_THE_GATE = ('"cradle-to-gate"', '"gate-to-gate"')

#: The open contradictions that keep entry ``k`` back from the model of binding ``b``, product ``p`` (a subquery for
#: knowledge_seen.py ``OPEN``): reported for this version, this product data and this family.
HELD = (
    "SELECT 1 FROM knowledge_conflict c WHERE c.binding_id = b.id AND c.knowledge_id = k.id AND c.version = k.version "
    "AND c.closed_at IS NULL AND c.product_revision_id = b.product_revision_id AND c.family_key IS p.family_key"
)


# -- what an entry can collide with -----------------------------------------------------------------------
def _settings(profile_body: str | None, rules: str | None) -> dict[str, str]:
    """What binds beside the entries, by the name a marking keeps: ``profile: boundary``, ``rule R3`` → its value as
    JSON. The settings that only steer a run reach no worker, so none can contradict them."""
    body = filled(json.loads(profile_body)) if profile_body else {}
    out = {f"profile: {key}": json.dumps(value, ensure_ascii=False, sort_keys=True)
           for key, value in body.items() if key not in RUN_ONLY}
    for rule in json.loads(rules) if rules else []:
        if isinstance(rule, dict) and rule.get("id"):
            out[f"rule {rule['id']}"] = json.dumps(rule.get("text") or "", ensure_ascii=False)
    return out


def _latest_settings(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, str]:
    def last(column: str, table: str) -> str | None:
        row = conn.execute(f"SELECT {column} FROM {table} WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                           (portfolio_id,)).fetchone()
        return row[0] if row else None

    return _settings(last("body", "profile_revision"), last("rules", "rule_revision"))


def _run_settings(conn: sqlite3.Connection, task_id: str) -> dict[str, str]:
    """The settings the task's run works under: what its worker was told."""
    row = conn.execute("SELECT pr.body, rr.rules FROM task t JOIN run r ON r.id = t.run_id "
                       "LEFT JOIN profile_revision pr ON pr.id = r.profile_revision_id "
                       "LEFT JOIN rule_revision rr ON rr.id = r.rule_revision_id WHERE t.id = ?", (task_id,)).fetchone()
    return _settings(row["body"], row["rules"]) if row else {}


def _words(text: str) -> str:
    return " ".join(re.sub(r"[^a-z]+", " ", text.lower()).split())


def _canonical(raw: str, settings: dict[str, str]) -> str | None:
    """The name a marking keeps for what a worker named: an entry's id, a rule's, or a profile setting by its key, its
    name on the profile page or a path into it (``transport_defaults.distribution_km``). None for anything else."""
    text = " ".join(raw.split())
    if found := _ENTRY.match(text):
        return found.group(1).upper()
    if found := _RULE.match(text):
        name = f"rule {(found.group(1) or found.group(2)).upper()}"
        return name if name in settings else None
    found = _PROFILE.match(text)
    said = _words(found.group(1) if found else text)
    keys = [name.removeprefix("profile: ") for name in settings if name.startswith("profile: ")]
    for key in sorted(keys, key=len, reverse=True):
        names = (_words(key), _words(LABELS.get(key, key)))
        # After "profile" a path into the setting may follow; a bare name has to be one.
        if said in names or (found and any(said.startswith(f"{name} ") for name in names)):
            # A boundary that ends at the factory gate is what leaves distribution out: the worker reads it under
            # "Distribution" (main/orchestration/briefing.ts), and only another boundary would end the contradiction.
            if key == "transport_defaults" and settings.get("profile: boundary") in _AT_THE_GATE:
                return "profile: boundary"
            return f"profile: {key}"
    return None


def label(other: str) -> str:
    """A counterpart as a person and a worker read it: ``profile: system boundary``."""
    key = other.removeprefix("profile: ")
    return f"profile: {LABELS.get(key, key.replace('_', ' '))}" if key != other else other


def clean(conn: sqlite3.Connection, task_id: str, answers: list[dict]) -> str | None:
    """Put the counterparts the answers name into the form a marking keeps, in place; or the sentence that says which
    of them is none. Only "unclear" carries any: next to another answer they are dropped."""
    if not any(a.get("conflicts_with") for a in answers):
        return None
    settings = _run_settings(conn, task_id)
    active = {r["id"] for r in conn.execute(
        "SELECT k.id FROM knowledge k JOIN run r ON r.portfolio_id = k.portfolio_id JOIN task t ON t.run_id = r.id "
        "WHERE t.id = ? AND k.state = 'active'", (task_id,))}
    wrong: list[str] = []
    for a in answers:
        named = a.pop("conflicts_with", None) or []
        if a.get("result") != "unclear":
            continue
        kept: dict[str, None] = {}
        for raw in named:
            other = _canonical(str(raw), settings)
            if other is None or (other.startswith("K-") and other not in active):
                wrong.append(f"{str(raw)[:80]!r}")
            elif other != str(a.get("id") or "").upper():
                kept[other] = None
        if kept:
            a["conflicts_with"] = list(kept)
    if not wrong:
        return None
    names = ", ".join(f'"{label(s)}"' for s in settings)
    return (f"conflicts_with names what an entry contradicts, and these are none of it: {', '.join(wrong[:10])}. It takes "
            f'the id of a knowledge entry in force ("K-0005") and: {names}. Correct it, or leave conflicts_with out when '
            "the entry contradicts none of them, and send finish again with every answer.")


# -- marking ---------------------------------------------------------------------------------------------
def record(conn: sqlite3.Connection, binding_id: str, task_id: str, attempt_id: str, answers: list[dict],
           read: dict[str, int]) -> None:
    """The contradictions a published re-check attempt named, in the publishing transaction. ``answers``: those for the
    entries it was handed; ``read``: the version of each entry its worker had before it. What the model reported of
    these entries before is answered by this. A counterpart that has changed since the worker read it is not marked:
    the entry stays open, to be asked against what holds now."""
    ctx = conn.execute("SELECT b.product_revision_id, p.family_key, p.portfolio_id FROM binding b JOIN product p "
                       "ON p.id = b.product_id WHERE b.id = ?", (binding_id,)).fetchone()
    if ctx is None:
        return
    at = now_iso()
    entries = {r["id"]: r["version"] for r in conn.execute(
        "SELECT id, version FROM knowledge WHERE portfolio_id = ? AND state = 'active'", (ctx["portfolio_id"],))}
    then, latest = _run_settings(conn, task_id), _latest_settings(conn, ctx["portfolio_id"])
    for a in answers:
        kid, version = str(a.get("id") or "").upper(), a.get("version")
        conn.execute("UPDATE knowledge_conflict SET closed_at = ?, closed_by = 'answered' WHERE binding_id = ? "
                     "AND knowledge_id = ? AND closed_at IS NULL", (at, binding_id, kid))
        if a.get("result") != "unclear" or entries.get(kid) != version:
            continue
        for other in a.get("conflicts_with") or []:
            if other.startswith("K-"):
                stands, other_version, value = entries.get(other), entries.get(other), None
                if stands is None or read.get(other, stands) != stands:
                    continue
            else:
                other_version, value = None, latest.get(other)
                if value is None or then.get(other) != value:
                    continue
            conn.execute(
                "INSERT INTO knowledge_conflict (binding_id, knowledge_id, version, other, other_version, other_value, "
                "reason, task_id, attempt_id, product_revision_id, family_key, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "
                "?, ?) ON CONFLICT (binding_id, knowledge_id, version, other) DO UPDATE SET "
                # Named again: open again. A note stays only while the counterpart reads as it did when it was written.
                "note = CASE WHEN closed_by = 'changed' THEN NULL ELSE note END, closed_at = NULL, closed_by = NULL, "
                "other_version = excluded.other_version, other_value = excluded.other_value, reason = excluded.reason, "
                "task_id = excluded.task_id, attempt_id = excluded.attempt_id, "
                "product_revision_id = excluded.product_revision_id, family_key = excluded.family_key, at = excluded.at",
                (binding_id, kid, version, other, other_version, value, str(a.get("reason") or "")[:1000], task_id,
                 attempt_id, ctx["product_revision_id"], ctx["family_key"], at))


def _changed(conn: sqlite3.Connection, where: str, args: tuple) -> None:
    # Settled ones too: a note about how two entries go together says nothing once one of them reads otherwise.
    conn.execute(f"UPDATE knowledge_conflict SET closed_at = COALESCE(closed_at, ?), closed_by = 'changed' WHERE {where}",
                 (now_iso(), *args))


def entry_moved(conn: sqlite3.Connection, kid: str) -> None:
    """The entry was corrected or withdrawn: every contradiction it is a side of is over."""
    _changed(conn, "knowledge_id = ? OR other = ?", (kid, kid))


def settings_moved(conn: sqlite3.Connection, portfolio_id: str) -> None:
    """A new profile or rule revision was written: the contradictions with a setting or rule that reads otherwise now,
    or is gone, are over."""
    latest = _latest_settings(conn, portfolio_id)
    held = conn.execute("SELECT DISTINCT c.other, c.other_value FROM knowledge_conflict c JOIN knowledge k "
                        "ON k.id = c.knowledge_id WHERE k.portfolio_id = ? AND c.other_version IS NULL",
                        (portfolio_id,)).fetchall()
    for r in held:
        if latest.get(r["other"]) != r["other_value"]:
            _changed(conn, "other = ? AND other_value = ? AND knowledge_id IN (SELECT id FROM knowledge WHERE "
                           "portfolio_id = ?)", (r["other"], r["other_value"], portfolio_id))


# -- for a person ----------------------------------------------------------------------------------------
_PAIR = "((c.knowledge_id = ? AND c.other = ?) OR (c.knowledge_id = ? AND c.other = ?))"


def _side(conn: sqlite3.Connection, name: str, value: str | None) -> dict:
    if not name.startswith("K-"):
        return {"name": name, "label": label(name), "value": json.loads(value) if value else None}
    row = conn.execute("SELECT version, body FROM knowledge WHERE id = ?", (name,)).fetchone()
    body = json.loads(row["body"])
    return {"name": name, "label": name, "version": row["version"], "topic": body.get("topic"),
            "statement": body.get("statement")}


def listing(portfolio_id: str) -> dict:
    """The open contradictions, those most models name first: both sides as they read now, the models that named the
    pair with their reasons, and what a person said about it before."""
    with store.reading() as conn:
        if conn is None:
            return {"conflicts": []}
        pairs: dict[tuple[str, ...], dict[str, Any]] = {}
        for r in conn.execute(
                "SELECT c.*, b.database, json_extract(pr.normalized, '$.name') AS product_name, "
                "(SELECT t.chat_id FROM task t WHERE t.id = c.task_id) AS chat_id FROM knowledge_conflict c "
                "JOIN knowledge k ON k.id = c.knowledge_id JOIN binding b ON b.id = c.binding_id AND b.state != 'deleted' "
                "JOIN product p ON p.id = b.product_id LEFT JOIN product_revision pr ON pr.id = p.current_revision_id "
                "WHERE k.portfolio_id = ? AND c.closed_at IS NULL ORDER BY c.at, c.knowledge_id, c.other, c.binding_id",
                (portfolio_id,)):
            pair = pairs.setdefault(tuple(sorted((r["knowledge_id"], r["other"]))), {
                "entry": r["knowledge_id"], "other": r["other"], "value": r["other_value"], "models": {}, "note": None})
            pair["note"] = pair["note"] or r["note"]
            pair["models"].setdefault(r["binding_id"], {
                "binding_id": r["binding_id"], "database": r["database"], "product_name": r["product_name"],
                "chat_id": r["chat_id"], "entry": r["knowledge_id"], "reason": r["reason"], "at": r["at"]})
        out = [{"entry": _side(conn, p["entry"], None), "other": _side(conn, p["other"], p["value"]),
                "models": list(p["models"].values())[:MODELS_SHOWN], "model_count": len(p["models"]), "note": p["note"]}
               for p in pairs.values()]
        # The page shows the datasets a statement cites by name.
        entries = [side for c in out for side in (c["entry"], c["other"]) if "statement" in side]
        for side, named in zip(entries, cited_datasets.with_names(conn, entries), strict=True):
            side["datasets"] = named["datasets"]
    return {"conflicts": sorted(out, key=lambda c: -c["model_count"])}


def settle(portfolio_id: str, entry: str, other: str, note: str) -> dict:
    """A person says that both sides hold, and how they go together: the contradiction is closed, and the models that
    named it get the entry again at their next re-check, with the note. How many models that is."""
    said = " ".join(note.split())[:MAX_NOTE]
    if not said:
        raise PrismError("Say how the two go together: the AI workers read it with the entry.",
                         code="conflict_note_missing", status_code=400)
    with store.writing() as conn:
        where = f"c.closed_at IS NULL AND {_PAIR} AND c.knowledge_id IN (SELECT id FROM knowledge WHERE portfolio_id = ?)"
        args = (entry, other, other, entry, portfolio_id)
        models = conn.execute(f"SELECT COUNT(DISTINCT c.binding_id) FROM knowledge_conflict c JOIN binding b "
                              f"ON b.id = c.binding_id AND b.state != 'deleted' WHERE {where}", args).fetchone()[0]
        done = conn.execute(f"UPDATE knowledge_conflict AS c SET closed_at = ?, closed_by = 'person', note = ? "
                            f"WHERE {where}", (now_iso(), said, *args)).rowcount
        if not done:
            raise PrismError("This contradiction is not open any more.", code="conflict_not_open", status_code=409,
                             hint="Reload the knowledge base.")
        # One note per pair: a model that did not name it again still holds the one this replaces.
        conn.execute(f"UPDATE knowledge_conflict AS c SET note = ? WHERE c.note IS NOT NULL AND c.closed_by IS NOT "
                     f"'changed' AND {_PAIR} AND c.knowledge_id IN (SELECT id FROM knowledge WHERE portfolio_id = ?)",
                     (said, *args))
    return {"models": models}


def notes(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, list[dict]]:
    """What a person said on the contradictions of an entry, for the worker it is handed to: entry id → ``{other,
    note}``, for either side of the pair, while both read as they did then."""
    out: dict[str, list[dict]] = {}
    for r in conn.execute(
            "SELECT c.knowledge_id, c.other, c.note FROM knowledge_conflict c JOIN knowledge k ON k.id = c.knowledge_id "
            "WHERE k.portfolio_id = ? AND c.note IS NOT NULL AND c.closed_by IS NOT 'changed' ORDER BY c.at DESC",
            (portfolio_id,)):
        for kid, other in ((r["knowledge_id"], r["other"]), (r["other"], r["knowledge_id"])):
            said = {"other": label(other), "note": r["note"]}
            if kid.startswith("K-") and said not in out.setdefault(kid, []):
                out[kid].append(said)
    return out
