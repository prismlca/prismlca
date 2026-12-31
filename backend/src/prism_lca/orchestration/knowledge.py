"""The knowledge base of a portfolio: decisions that hold for many products, written by workers and people,
valid the moment they are written, and versioned — an entry is replaced by naming the version that was read,
never overwritten by whoever saves last.

**One entry per question.** An entry has a topic, a scope (family, material, process, region, period; an
empty part means "any") and, when it carries a number, a typed key (``composition.water_fraction``). Among
the active entries of a portfolio, topic + scope and key + scope are each unique — checked in the write
transaction and held by a unique index, so two products writing at once cannot both get through. A new
entry that only resembles an existing one in an overlapping scope (most of the topic's words) is refused
too, with the candidates, until the writer says it is a different matter (``distinct_from``): two entries
that contradict each other never stand side by side unnoticed.

**Whom an entry is for.** A person names its family, or none for every family. A worker names no family: its entry
belongs to the family it was written in, and which others it concerns is sorted afterwards (knowledge_families.py).

**Read before writing.** A worker's new entry waits until the worker has read every entry that holds for its own
family (knowledge_families.holding). A correction of another worker's entry
waits for the same, that entry included; its own a worker corrects at any time.

**Uses.** Applying an entry records which version a model used (``knowledge_use``, one row per entry and
model). Correcting or withdrawing an entry names every model that used an older version, and the models
already published or accepted on it become ``stale`` with the reason. A model still being built is checked
when it is published (bindings.py).

Agent-facing refusals are answered, not raised (:class:`Refusal`): the worker reads the sentence and the
entries it names, and acts on them.
"""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    cited_datasets,
    entry_objections,
    knowledge_conflicts,
    knowledge_families,
    store,
)

SCOPE_FIELDS = ("family", "material", "process", "region", "period")
#: Said for a scope part that is empty: the entry holds for any.
ANY = ""
#: Words of a topic shorter than this do not count when topics are compared.
MIN_WORD = 4
#: Share of the shorter topic's words another topic must have for the two to be "similar".
SIMILAR = 0.6
MAX_TEXT = 2000
MAX_HITS = 12
#: How many characters of entries, as JSON, one refusal carries when the caller names no ``room``: an answer must reach
#: the model whole, or the worker's tool counts none of it as read. The main process names the room its model's context
#: leaves one answer, and every unread entry comes at once as far as it goes; the rest at the next call. One entry
#: always fits, for every field of an entry is bounded.
UNREAD_CHARS = 20_000
#: What each entry adds to a refusal beside its own JSON: its ``used_by`` (knowledge_reach.py), its id in the sentence.
NAMED_CHARS = 80
MAX_KEY = 120
#: The ids one write may name in distinct_from. A refusal over several answers asks for the ids named so far plus
#: its own, so this bounds how many similar entries a write can get past, not how many one answer names.
MAX_DISTINCT = 200
#: The topic of a family's playbook, written by a person at the release of its pilots (pilots.py).
PLAYBOOK_TOPIC = "Playbook"


class Refusal(Exception):
    """A write the knowledge base does not take, with the entries the writer has to read first."""

    def __init__(self, message: str, entries: list[dict] | None = None, code: str = "knowledge_refused"):
        super().__init__(message)
        self.message = message
        self.entries = entries or []
        self.code = code

    def as_error(self) -> PrismError:
        return PrismError(self.message, code=self.code, status_code=409)


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def norm(text: Any) -> str:
    """Lower case, accents and punctuation gone, single spaces: what two spellings of one topic share."""
    s = unicodedata.normalize("NFKD", str(text or "")).encode("ascii", "ignore").decode()
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s.lower()).split())


def norm_key(key: Any) -> str:
    s = unicodedata.normalize("NFKD", str(key or "")).encode("ascii", "ignore").decode().lower()
    return ".".join(p for p in re.sub(r"[^a-z0-9_.]+", "_", s).split(".") if p.strip("_"))


def _text(value: Any, name: str, required: bool = True, limit: int = MAX_TEXT) -> str:
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise Refusal(f"{name} is required.", code="knowledge_invalid")
        return ""
    if not isinstance(value, str):
        raise Refusal(f"{name} must be text.", code="knowledge_invalid")
    return " ".join(value.split())[:limit] if limit <= 200 else value.strip()[:limit]


def _num(value: Any, name: str) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool) or not isinstance(value, int | float) or value != value:
        raise Refusal(f"{name} must be a number.", code="knowledge_invalid")
    return float(value)


def clean_scope(raw: Any, default_family: str | None) -> dict:
    """The scope as stored: each part a short text or empty. A family left out is the writer's own family;
    ``"all"`` (or ``"*"``) widens the entry to every family of the portfolio."""
    raw = raw if isinstance(raw, dict) else {}
    out = {}
    for part in SCOPE_FIELDS:
        value = raw.get(part)
        if part == "family" and value is None:
            value = default_family or ANY
        text = " ".join(str(value or "").split())[:120]
        out[part] = ANY if text.lower() in ("all", "*", "any") else text
    return out


def scope_sig(scope: dict) -> str:
    return "|".join(norm(scope.get(p)) for p in SCOPE_FIELDS)


def _words(text: str) -> set[str]:
    return {w for w in norm(text).split() if len(w) >= MIN_WORD}


def _overlaps(a: dict, b: dict) -> bool:
    """Whether two scopes can meet one product: each part equal, or empty on one side."""
    return all(not norm(a.get(p)) or not norm(b.get(p)) or norm(a.get(p)) == norm(b.get(p)) for p in SCOPE_FIELDS)


def entry_of(row: sqlite3.Row, uses: int | None = None) -> dict:
    body = json.loads(row["body"])
    out = {
        "id": row["id"], "version": row["version"], "state": row["state"],
        "topic": body.get("topic"), "statement": body.get("statement"), "scope": body.get("scope") or {},
        "key": body.get("key"), "value": body.get("value"), "unit": body.get("unit"),
        "low": body.get("low"), "high": body.get("high"), "estimated": body.get("estimated"),
        "basis": body.get("basis"), "author": body.get("author") or {},
        "family": row["family_key"], "seen": bool(row["seen_at"]) or (body.get("author") or {}).get("kind") == "person",
        "created_at": row["created_at"], "updated_at": row["updated_at"] or row["created_at"],
    }
    if uses is not None:
        out["uses"] = uses
    return out


def brief(row: sqlite3.Row) -> dict:
    """An entry as a refusal names it: enough to apply it, or to replace it with its version."""
    e = entry_of(row)
    out = {k: e[k] for k in ("id", "version", "topic", "statement", "scope", "key", "value", "unit", "low", "high",
                             "estimated")}
    out["key"] = out["key"] and out["key"][:MAX_KEY]  # bounded since it is written; an older entry is cut here
    return out


def _next_id(conn: sqlite3.Connection) -> str:
    top = 0
    for (kid,) in conn.execute("SELECT id FROM knowledge WHERE id LIKE 'K-%'"):
        if kid[2:].isdigit():
            top = max(top, int(kid[2:]))
    return f"K-{top + 1:04d}"


# -- what a write must hold ------------------------------------------------------------------------------
def _fields(raw: dict, default_family: str | None, base: dict | None = None) -> dict:
    """The entry's content from a write or a replacement (``base``: the version replaced; what the
    replacement leaves out stays as it was)."""
    base = base or {}

    def pick(name: str) -> Any:
        return raw[name] if name in raw and raw[name] is not None else base.get(name)

    out = {
        "topic": _text(pick("topic"), "topic", limit=200),
        "statement": _text(pick("statement"), "statement"),
        "basis": _text(pick("basis"), "basis (why it holds, and where it comes from)"),
        "key": norm_key(pick("key"))[:MAX_KEY] or None,
        "value": _num(pick("value"), "value"),
        "unit": _text(pick("unit"), "unit", required=False, limit=40) or None,
        "low": _num(pick("low"), "low"),
        "high": _num(pick("high"), "high"),
        "scope": clean_scope(raw["scope"] if "scope" in raw else base.get("scope"), default_family),
    }
    estimated = pick("estimated")
    if not isinstance(estimated, bool):
        raise Refusal(
            "estimated is required: true when the value or choice is an estimate, false when a source states it.",
            code="knowledge_invalid",
        )
    out["estimated"] = estimated
    if out["value"] is not None and not out["key"]:
        raise Refusal(
            "A number needs a key, so that no two entries can give two numbers for one quantity: name the quantity "
            'in key (for example "composition.water_fraction"), and the unit in unit.',
            code="knowledge_invalid",
        )
    if out["low"] is not None and out["high"] is not None and out["low"] > out["high"]:
        raise Refusal("low is above high.", code="knowledge_invalid")
    return out


def _known_family(conn: sqlite3.Connection, portfolio_id: str, fields: dict, *,
                  before: str | None = None) -> None:
    """The family a scope names is one of the portfolio's, in its spelling: an entry for a family no product
    has holds for none. A family the entry had already (``before``) stays, though its products moved on."""
    named = fields["scope"]["family"]
    if not named or named == before:
        return
    families = sorted({r[0] for r in conn.execute(
        "SELECT DISTINCT family_key FROM product WHERE portfolio_id = ? AND family_key IS NOT NULL", (portfolio_id,))})
    match = next((f for f in families if norm(f) == norm(named)), None)
    if match is not None:
        fields["scope"]["family"] = match
        return
    listed = ", ".join(f'"{f}"' for f in families) or "none"
    raise Refusal(
        f'No family of this portfolio is called "{named}", so the entry would hold for no product. Its families: '
        f"{listed}. Name one of them, or none for every family.",
        code="knowledge_invalid")


def _product_specific(fields: dict, product: dict | None) -> bool:
    if not product:
        return False
    text = norm(f"{fields['topic']} {fields['statement']}")
    marks = [product.get("name"), product.get("article_no"), product.get("gtin"), product.get("key")]
    return any(len(norm(m)) >= 5 and f" {norm(m)} " in f" {text} " for m in marks if m)


def _check_unique(conn: sqlite3.Connection, portfolio_id: str, fields: dict, skip: str | None,
                  distinct_from: list[str], spread: bool = False) -> tuple[str, str | None, list[sqlite3.Row]]:
    """The entry's signatures and the active entries similar to it, after checking that no other active entry
    already answers its question (that refusal is raised here; what a similar entry asks of the writer is the
    caller's: :func:`_refuse` for a new entry, :func:`_read_before_correcting` for a correction)."""
    sig = scope_sig(fields["scope"])
    topic_sig = f"{norm(fields['topic'])}@{sig}"
    key_sig = f"{fields['key']}@{sig}" if fields["key"] else None
    others = [r for r in conn.execute(
        "SELECT * FROM knowledge WHERE portfolio_id = ? AND state = 'active' AND id IS NOT ?", (portfolio_id, skip)
    )]
    for r in others:
        if key_sig and r["key_sig"] == key_sig:
            raise Refusal(
                f"{r['id']} (v{r['version']}) already gives {fields['key']} for this scope. Use apply with it, "
                "or knowledge_replace naming its version and the reason it is wrong.", [brief(r)], "knowledge_exists")
        if r["topic_sig"] == topic_sig:
            raise Refusal(
                f"{r['id']} (v{r['version']}) already settles this topic for this scope. Use apply with it, "
                "or knowledge_replace naming its version and the reason it is wrong.", [brief(r)], "knowledge_exists")
    mine = _words(fields["topic"])
    # Scopes meet by family where the families are one, or where the other entry holds for this one's.
    reaching = knowledge_families.holding(conn, portfolio_id, fields["scope"]["family"] or None) if spread else set()
    similar = []
    for r in others:
        if r["id"] in distinct_from:
            continue
        body = json.loads(r["body"])
        theirs = _words(body.get("topic") or "")
        shared = len(mine & theirs) / max(1, min(len(mine), len(theirs)))
        same_key = fields["key"] and body.get("key") == fields["key"]
        scope = body.get("scope") or {}
        if r["id"] in reaching:
            scope = {**scope, "family": ANY}
        if (same_key or (mine and theirs and shared >= SIMILAR)) and _overlaps(fields["scope"], scope):
            similar.append(r)
    return topic_sig, key_sig, similar


def _has_read(row: sqlite3.Row, shown: dict[str, int], attempt_id: str | None) -> bool:
    """Whether the worker's attempt has read the entry at its current version: it was shown it, or wrote it itself."""
    return shown.get(row["id"]) == row["version"] or bool(
        attempt_id and (json.loads(row["body"]).get("author") or {}).get("attempt_id") == attempt_id)


def _unread(conn: sqlite3.Connection, portfolio_id: str, fields: dict, shown: dict[str, int],
            attempt_id: str | None, target: str | None = None) -> list[sqlite3.Row]:
    """The active entries that hold for the write's family and that the worker's attempt has not read at their
    current version (``shown``: id -> version, as its tool counted what reached the model), closest to the write first.

    The family alone decides (knowledge_families.py: its own entries, and those of others that concern it); for an
    entry of every family, all of them count. Material and process are the workers' own words, and two spellings of one
    material would hide an entry the writer has to see. What this attempt wrote itself it has read. ``distinct_from``
    waives nothing here: it names ids, and a version written since is unread all the same. ``target``, the entry a
    correction replaces, is one to read whatever family it has now: a correction may move it to another."""
    family = fields["scope"]["family"]
    reaching = knowledge_families.holding(conn, portfolio_id, family) if family else None
    unread = [r for r in conn.execute("SELECT * FROM knowledge WHERE portfolio_id = ? AND state = 'active'",
                                      (portfolio_id,))
              if not _has_read(r, shown, attempt_id)
              and (r["id"] == target or reaching is None or r["id"] in reaching)]
    mine = _words(f"{fields['topic']} {fields['statement']}")

    def closeness(r: sqlite3.Row) -> float:
        body = json.loads(r["body"])
        theirs = _words(f"{body.get('topic') or ''} {body.get('statement') or ''}")
        return len(mine & theirs) / max(1.0, (len(mine) * len(theirs)) ** 0.5)

    # Closest first; as close, the most recently written or corrected first, then by id.
    unread.sort(key=lambda r: r["id"])
    unread.sort(key=lambda r: r["updated_at"] or r["created_at"], reverse=True)
    unread.sort(key=closeness, reverse=True)
    return unread


def _page(rows: list[sqlite3.Row], room: int) -> list[dict]:
    """The first entries that fit ``room`` characters of one answer, one always."""
    out, size = [], 0
    for r in rows:
        e = brief(r)
        size += len(json.dumps(e, ensure_ascii=False)) + NAMED_CHARS
        if out and size > room:
            break
        out.append(e)
    return out


def _later(more: int) -> str:
    return f" {more} more are named at your next call." if more else ""


def _refuse(similar: list[sqlite3.Row], unread: list[sqlite3.Row], waived: list[str], room: int) -> None:
    """One refusal of a new entry for both: the similar entries, which take ``distinct_from`` to write past, and the
    unread ones, which only have to be read — as many as fit one answer (:func:`_page`), similar first, the rest at
    the next call. Sending the call again after reading them is enough for the unread ones; no ``distinct_from`` is
    asked for them. The ``distinct_from`` it asks for keeps the ids the call named already (``waived``): similar
    entries can take more than one answer, and a call that named only the last page's would meet the first page's
    again."""
    known = {r["id"] for r in similar}
    rows = similar + [r for r in unread if r["id"] not in known]
    page = _page(rows, room)
    later = _later(len(rows) - len(page))
    alike, named = page[:len(similar)], page[len(similar):]
    unread_ids = ", ".join(e["id"] for e in named)
    if alike:
        ids = ", ".join(e["id"] for e in alike)
        asked = ", ".join(dict.fromkeys([*waived, *(e["id"] for e in alike)]))
        also = (f" Read too, below: {unread_ids}, which hold for this scope and have not been shown to you at their "
                "current version." if named else "")
        raise Refusal(
            f"Similar entries exist for an overlapping scope: {ids}. If one of them settles your question, use "
            "apply with it (or knowledge_replace it with a reason). If yours is a different matter, write it again "
            f"with distinct_from: [{asked}].{also}{later}", page, "knowledge_similar")
    if named:
        raise Refusal(
            f"Not saved: {unread_ids} hold for this scope and have not been shown to you at their current version "
            "(below, closest first). Check them against your question and the rules. If one settles it, apply it and "
            "change your model where it has to, within your task (apply itself changes nothing in the model); if one "
            "is wrong for the products it is for, knowledge_replace it with the reason; if one only does not fit this "
            f"product, leave it and record what holds here with assume. Otherwise send this call again.{later}",
            page, "knowledge_unread")


def _read_before_correcting(conn: sqlite3.Connection, row: sqlite3.Row, fields: dict, shown: dict[str, int],
                            author: dict, room: int) -> None:
    """What a worker has to have read before it corrects an entry. Its own — its task wrote the version in force —
    nothing: it may correct that at any time. Another's: the entry as it stands, and what holds where the corrected
    one will, as for a new entry (:func:`_unread`). Not only the entries whose topic resembles it: the comparison is
    one of words, and would miss an entry that settles the same matter in others."""
    before = json.loads(row["body"])
    if author.get("task_id") and (before.get("author") or {}).get("task_id") == author["task_id"]:
        return
    kid = row["id"]
    unread = _unread(conn, row["portfolio_id"], fields, shown, author.get("attempt_id"), target=kid)
    if not unread:
        return
    unread.sort(key=lambda r: r["id"] != kid)
    page = _page(unread, room)
    raise Refusal(
        f"Not corrected yet: you have not been shown {', '.join(e['id'] for e in page)} at the current version; read "
        f"below what {kid} says now and what your correction will stand beside. If {kid} is still wrong for the "
        "products it is for, send this call again; if it only does not fit this product, leave it and record what "
        f"holds here with assume.{_later(len(unread) - len(page))}", page, "knowledge_unread")


def _insert_version(conn: sqlite3.Connection, kid: str, version: int, body: dict, reason: str | None) -> None:
    conn.execute(
        "INSERT INTO knowledge_version (knowledge_id, version, body, reason, created_at) VALUES (?, ?, ?, ?, ?)",
        (kid, version, _dump(body), reason, now_iso()),
    )


def write(conn: sqlite3.Connection, portfolio_id: str, raw: dict, author: dict, *,
          default_family: str | None, product: dict | None = None, distinct_from: list[str] | None = None,
          shown: dict[str, int] | None = None, room: int = UNREAD_CHARS) -> dict:
    """A new entry, valid at once. Raises :class:`Refusal` with what to do instead. ``shown``: what a worker's
    attempt has read of the base (id -> version); given, the write waits until it has read every entry of its
    scope at its current version. A person, a decision's answer and the pilots' release write without. ``room``: how
    many characters of entries one refusal may carry."""
    fields = _fields(raw, default_family)
    _known_family(conn, portfolio_id, fields)
    if _product_specific(fields, product):
        raise Refusal(
            "That names this product: a fact about one product is an assumption, recorded with assume. The "
            "knowledge base holds what other products will need too.", code="knowledge_product_specific")
    # A worker's entry: which other families it concerns is sorted afterwards.
    spread = author.get("kind") == "agent"
    topic_sig, key_sig, similar = _check_unique(conn, portfolio_id, fields, None, list(distinct_from or []), spread)
    _refuse(similar, [] if shown is None else _unread(conn, portfolio_id, fields, shown, author.get("attempt_id")),
            list(distinct_from or []), room)
    kid, now = _next_id(conn), now_iso()
    body = {**fields, "author": author}
    family = fields["scope"]["family"] or None
    conn.execute(
        "INSERT INTO knowledge (id, portfolio_id, family_key, version, state, body, created_at, created_by, key_sig, "
        "topic_sig, author_role, author_task_id, run_id, seen_at, updated_at, spread) "
        "VALUES (?, ?, ?, 1, 'active', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (kid, portfolio_id, family, _dump(body), now, author.get("label") or author.get("kind") or "",
         key_sig, topic_sig, author.get("role"), author.get("task_id"), author.get("run_id"),
         now if author.get("kind") == "person" else None, now, int(spread)),
    )
    _insert_version(conn, kid, 1, body, None)
    return entry_of(conn.execute("SELECT * FROM knowledge WHERE id = ?", (kid,)).fetchone())


def _current(conn: sqlite3.Connection, kid: str, portfolio_id: str | None = None) -> sqlite3.Row:
    """The entry; with ``portfolio_id``, only one of that portfolio (a worker reaches no other's)."""
    row = conn.execute("SELECT * FROM knowledge WHERE id = ?", (kid,)).fetchone()
    if row is None or (portfolio_id is not None and row["portfolio_id"] != portfolio_id):
        raise Refusal(f"There is no knowledge entry {kid} in this portfolio.", code="knowledge_not_found")
    return row


def _moved_on(row: sqlite3.Row, version: Any) -> Refusal | None:
    if row["state"] != "active":
        why = (json.loads(row["body"]).get("withdrawn") or {}).get("reason") or "no reason given"
        return Refusal(f"{row['id']} was withdrawn ({why}): it holds for no product any more.", [brief(row)],
                       "knowledge_withdrawn")
    if version != row["version"]:
        return Refusal(
            f"{row['id']} is at v{row['version']} now, not v{version}: read it below. Name v{row['version']} if it "
            "still has to change.", [brief(row)], "knowledge_moved_on")
    return None


def affected(conn: sqlite3.Connection, kid: str, below: int | None) -> list[dict]:
    """The models that used the entry — every one, or (``below``) those on a version older than that."""
    rows = conn.execute(
        "SELECT u.version, u.inherited, b.id AS binding_id, b.database, b.state, "
        "json_extract(pr.normalized, '$.name') AS product_name, b.product_id, "
        "(SELECT t.chat_id FROM task t WHERE t.id = b.task_id) AS chat_id "
        "FROM knowledge_use u JOIN binding b ON b.id = u.binding_id "
        "LEFT JOIN product p ON p.id = b.product_id LEFT JOIN product_revision pr ON pr.id = p.current_revision_id "
        "WHERE u.knowledge_id = ? AND b.state != 'deleted'" + (" AND u.version < ?" if below else "")
        + " ORDER BY product_name",
        (kid, below) if below else (kid,),
    ).fetchall()
    return [dict(r) for r in rows]


def _make_stale(conn: sqlite3.Connection, models: list[dict], reason: str) -> None:
    for m in models:
        if m["state"] in ("needs_review", "accepted"):
            conn.execute("UPDATE binding SET state = 'stale', stale_reason = ?, updated_at = ? WHERE id = ? "
                         "AND state IN ('needs_review','accepted')", (reason[:500], now_iso(), m["binding_id"]))
            m["state"] = "stale"


def replace(conn: sqlite3.Connection, kid: str, version: Any, raw: dict, reason: Any, author: dict, *,
            portfolio_id: str | None = None, shown: dict[str, int] | None = None, room: int = UNREAD_CHARS) -> dict:
    """The entry's next version, if ``version`` is the one the writer read. Answers the new entry and the
    models that used an older version (now stale where they were published). ``shown``, for a worker: what it
    has read of the base; what it must have read is :func:`_read_before_correcting`'s — naming the entry's version
    does not show what it says. An entry that resembles another can be corrected all the same, by a person as by a
    worker: the two stand beside each other already. Only one that would answer another's very question is refused."""
    row = _current(conn, kid, portfolio_id)
    if refusal := _moved_on(row, version):
        raise refusal
    why = _text(reason, "reason (why the entry was wrong)")
    old = json.loads(row["body"])
    fields = _fields(raw, old.get("scope", {}).get("family") or None, base=old)
    _known_family(conn, row["portfolio_id"], fields, before=old.get("scope", {}).get("family"))
    topic_sig, key_sig, _similar = _check_unique(conn, row["portfolio_id"], fields, kid, [kid])
    # The release of a family finds its playbook by topic and scope (pilot_release._playbook): under others the next
    # release would write a second playbook beside it, and the followers would read both.
    if row["family_key"] and norm(old["topic"]) == norm(PLAYBOOK_TOPIC) and topic_sig != row["topic_sig"]:
        raise Refusal(f"A family's playbook keeps the topic “{PLAYBOOK_TOPIC}” and its family: the next release "
                      "replaces it by them. Correct its statement instead.")
    if shown is not None:
        _read_before_correcting(conn, row, fields, shown, author, room)
    body = {**fields, "author": author}
    new_version = row["version"] + 1
    # A person who names another family says whom it is for; otherwise whom it concerns is sorted anew.
    spread = bool(row["spread"]) and fields["scope"]["family"] == (old.get("scope") or {}).get("family", ANY)
    # The writer of the version in force: a pilot's correction shows at its family's release, a follower's
    # among the followers' new entries, as a new entry of theirs would.
    conn.execute(
        "UPDATE knowledge SET version = ?, body = ?, key_sig = ?, topic_sig = ?, family_key = ?, updated_at = ?, "
        "seen_at = ?, author_role = ?, author_task_id = ?, run_id = ?, spread = ? WHERE id = ? AND version = ?",
        (new_version, _dump(body), key_sig, topic_sig, fields["scope"]["family"] or None, now_iso(),
         now_iso() if author.get("kind") == "person" else None, author.get("role"), author.get("task_id"),
         author.get("run_id"), int(spread), kid, row["version"]),
    )
    _insert_version(conn, kid, new_version, body, why)
    knowledge_conflicts.entry_moved(conn, kid)
    models = affected(conn, kid, new_version)
    _make_stale(conn, models, f"{kid} was corrected to v{new_version}: {why}")
    return {"entry": entry_of(_current(conn, kid)), "affected": models}


def withdraw(conn: sqlite3.Connection, kid: str, version: Any, reason: Any, author: dict) -> dict:
    row = _current(conn, kid)
    if refusal := _moved_on(row, version if version is not None else row["version"]):
        raise refusal
    why = _text(reason, "reason (why the entry no longer holds)")
    body = {**json.loads(row["body"]), "withdrawn": {"reason": why, "by": author, "at": now_iso()}}
    conn.execute("UPDATE knowledge SET state = 'withdrawn', body = ?, updated_at = ? WHERE id = ?",
                 (_dump(body), now_iso(), kid))
    _insert_version(conn, kid, row["version"] + 1, body, f"withdrawn: {why}")
    conn.execute("UPDATE knowledge SET version = ? WHERE id = ?", (row["version"] + 1, kid))
    knowledge_conflicts.entry_moved(conn, kid)
    models = affected(conn, kid, None)
    _make_stale(conn, models, f"{kid} was withdrawn: {why}")
    return {"entry": entry_of(_current(conn, kid)), "affected": models}


def apply(conn: sqlite3.Connection, kid: str, version: Any, binding_id: str, task_id: str, attempt_id: str,
          how: str, *, inherited: bool = False, portfolio_id: str | None = None) -> dict:
    row = _current(conn, kid, portfolio_id)
    if refusal := _moved_on(row, version):
        raise refusal
    conn.execute(
        "INSERT INTO knowledge_use (knowledge_id, version, binding_id, attempt_id, how, task_id, inherited, at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (knowledge_id, binding_id) DO UPDATE SET version = excluded.version, "
        "attempt_id = excluded.attempt_id, how = excluded.how, task_id = excluded.task_id, "
        "inherited = excluded.inherited, at = excluded.at",
        (kid, row["version"], binding_id, attempt_id, how[:500], task_id, int(inherited), now_iso()),
    )
    return {"id": kid, "version": row["version"]}


def uses_of_binding(conn: sqlite3.Connection, binding_id: str) -> list[dict]:
    """What the model used, and whether each entry still stands at that version: for its dependency vector."""
    rows = conn.execute(
        "SELECT u.knowledge_id, u.version, k.version AS now, k.state FROM knowledge_use u "
        "JOIN knowledge k ON k.id = u.knowledge_id WHERE u.binding_id = ? ORDER BY u.knowledge_id", (binding_id,)
    ).fetchall()
    return [{"id": r["knowledge_id"], "version": r["version"],
             "current": r["state"] == "active" and r["version"] == r["now"]} for r in rows]


# -- reading ---------------------------------------------------------------------------------------------
def _uses(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, int]:
    return {
        r["knowledge_id"]: r["n"] for r in conn.execute(
            "SELECT u.knowledge_id, COUNT(*) AS n FROM knowledge_use u JOIN knowledge k ON k.id = u.knowledge_id "
            "JOIN binding b ON b.id = u.binding_id WHERE k.portfolio_id = ? AND b.state != 'deleted' "
            "GROUP BY u.knowledge_id", (portfolio_id,))
    }


def search(conn: sqlite3.Connection, portfolio_id: str, family: str | None, query: str | None,
           limit: int | None = MAX_HITS) -> list[dict]:
    """Active entries for a product of ``family``: the family's own, then those that concern it, then those of which
    nobody can say yet whether they do (knowledge_families.py); among them the closest to the query first, at most
    ``limit``. Without a query, all that apply, oldest first — but the family's playbook leads: a briefing reads it
    first, and as the newest entry of a family with many it would be cut off."""
    words = _words(query or "") or {w for w in norm(query or "").split() if len(w) > 2}
    out = []
    rank = {"home": 0, knowledge_families.YES: 1, "open": 2}
    reaching = knowledge_families.concerning(conn, portfolio_id, family or None)
    for r in conn.execute("SELECT * FROM knowledge WHERE portfolio_id = ? AND state = 'active'", (portfolio_id,)):
        if r["id"] not in reaching:
            continue
        e = entry_of(r)
        text = norm(" ".join(str(e.get(k) or "") for k in ("topic", "statement", "key", "basis"))
                    + " " + " ".join(str(v) for v in e["scope"].values()))
        hits = sum(1 for w in words if w in text)
        if words and not hits:
            continue
        lead = 0 if not words and r["family_key"] and norm(e["topic"]) == norm(PLAYBOOK_TOPIC) else 1
        out.append((lead, rank[reaching[r["id"]]], -hits, r["created_at"], e))
    return [e for *_, e in sorted(out, key=lambda t: t[:4])][:limit]


def written_by(conn: sqlite3.Connection, task_id: str) -> list[dict]:
    """The active entries whose current version the task's own worker wrote: one a person or another product's
    worker has corrected since is no longer its."""
    return [entry_of(r) for r in conn.execute(
        "SELECT * FROM knowledge WHERE author_task_id = ? AND author_role != 'person' AND state = 'active' ORDER BY id",
        (task_id,))]


#: Entries in one answer of the list; ``total`` counts every one the search keeps.
LIST_PAGE = 200


def listing(portfolio_id: str, query: str | None = None, group: str | None = None, *, offset: int = 0,
            limit: int = LIST_PAGE) -> dict:
    """The portfolio's entries with how many models use each, a page of them; ``group='unseen'``: entries
    of workers no person has seen yet, those most models use first. ``unseen`` counts those whatever is
    shown, so the page needs one call for the list and its tab's count."""
    with store.reading() as conn:
        if conn is None:
            return {"entries": [], "total": 0, "unseen": 0, "offset": offset, "limit": limit}
        uses = _uses(conn, portfolio_id)
        unseen = conn.execute("SELECT COUNT(*) FROM knowledge WHERE portfolio_id = ? AND " + _UNSEEN,
                              (portfolio_id,)).fetchone()[0]
        sql = "SELECT * FROM knowledge WHERE portfolio_id = ?"
        if group == "unseen":
            sql += " AND " + _UNSEEN
        rows = conn.execute(sql + " ORDER BY state = 'withdrawn', family_key IS NULL, family_key, id", (portfolio_id,))
        words = [w for w in norm(query or "").split() if len(w) > 1]
        out = []
        for r in rows:
            e = entry_of(r, uses.get(r["id"], 0))
            if words and not all(w in norm(json.dumps(e, ensure_ascii=False)) for w in words):
                continue
            out.append(e)
        if group == "unseen":
            out.sort(key=lambda e: -e["uses"])  # stable: equally used ones keep the list's order
        page = cited_datasets.with_names(conn, out[offset:offset + limit])
        entry_objections.attach(conn, portfolio_id, page)
        reach = knowledge_families.reach(conn, portfolio_id)
        for e in page:
            if e["id"] in reach:
                e["reach"] = reach[e["id"]]
    return {"entries": page, "total": len(out), "unseen": unseen, "offset": offset, "limit": limit}


#: The family of the pilot that wrote a knowledge entry — its scope may name another family, or none; ``''``
#: for a pilot without a family. Over ``knowledge``.
AUTHOR_FAMILY = ("COALESCE((SELECT COALESCE(a.family_key, '') FROM task a WHERE a.id = knowledge.author_task_id), "
                 "knowledge.family_key, '')")
#: Entries of workers no person has looked at. A pilot's entry is one of them only where the run released its family
#: itself (pilot_release.py); where a person releases it, the release shows the entry. The worker of a work order
#: counts as a pilot too, and no release follows it: its entries are among them always.
_UNSEEN = ("state = 'active' AND seen_at IS NULL AND (author_role = 'follower' OR (author_role = 'pilot' AND ("
           "EXISTS (SELECT 1 FROM run o WHERE o.id = knowledge.run_id AND o.kind = 'maintenance') OR EXISTS ("
           "SELECT 1 FROM pilot_release r WHERE r.run_id = knowledge.run_id AND r.released_by = 'auto' AND "
           f"r.family_key = {AUTHOR_FAMILY}))))")


def detail(kid: str) -> dict:
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No such knowledge entry.", code="orchestration_not_found", status_code=404)
        try:
            row = _current(conn, kid)
        except Refusal as r:
            raise PrismError(r.message, code=r.code, status_code=404) from None
        history = [
            {"version": v["version"], "reason": v["reason"], "created_at": v["created_at"], **json.loads(v["body"])}
            for v in conn.execute("SELECT * FROM knowledge_version WHERE knowledge_id = ? ORDER BY version DESC", (kid,))
        ]
        models = affected(conn, kid, None)
        entry = cited_datasets.with_names(conn, [entry_of(row, len(models))])[0]
        entry_objections.attach(conn, row["portfolio_id"], [entry])
        return {**entry, "history": history, "models": models, "families": knowledge_families.of_entry(conn, row)}


def mark_seen(portfolio_id: str, ids: list[str] | None) -> dict:
    with store.writing() as conn:
        sql = "UPDATE knowledge SET seen_at = ? WHERE portfolio_id = ? AND seen_at IS NULL"
        args: list[Any] = [now_iso(), portfolio_id]
        if ids is not None:
            sql += f" AND id IN ({','.join('?' * len(ids))})"
            args += ids
        return {"seen": conn.execute(sql, args).rowcount}
