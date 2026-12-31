"""Delivered values that look wrong: a worker reports one, a person judges it, and the list's owner corrects it at its
source.

**The product data are never changed here.** They come from the customer's master data; a value corrected only in this
program would be a second truth beside them. A doubt stands beside the delivered value: which field, what was
delivered, what is likely right and why.

**A doubt is about one delivered value**, so it holds for every revision whose field still has that value. A delivery
with another value settles it without anyone closing it, and one that brings the wrong value back finds it again.

**What a judgement does.** ``suspected`` (nobody judged it) and ``right`` (right as delivered) change no figure. While a
value is ``wrong``, no result is put per quantity by it (:meth:`Doubts.usable`): a figure known to be wrong is left out of
the comparisons instead of shown. The next worker on the product is told the judgement (briefing.py).
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any, Literal

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration.normalize import (
    EXTRA,
    QUANTITY_FIELDS,
    UNREAD,
    canonical_number,
    field_kind,
    parse_quantity,
)
from prism_lca.orchestration.quantities import quantities_in, quantity_of

SUSPECTED, WRONG, RIGHT = "suspected", "wrong", "right"
Verdict = Literal["suspected", "wrong", "right"]
MAX_LIKELY = 200
MAX_REASON = 1000
#: The quantity fields in a sentence; another field is named as the data name it.
_WORDS = {"mass_net": "net mass", "mass_gross": "gross mass"}

#: Before the products they name (portfolios.py ``delete``).
DELETE_FIRST = ("DELETE FROM product_doubt WHERE product_id IN (SELECT id FROM product WHERE portfolio_id = ?)",)


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


# -- a field and its value ----------------------------------------------------------------------------------
def value_of(fields: dict, field: str) -> Any:
    """A field's delivered value; ``extra.<label>`` names one of the list's own columns."""
    if field.startswith(f"{EXTRA}."):
        return (fields.get(EXTRA) or {}).get(field[len(EXTRA) + 1:])
    return None if field in (EXTRA, UNREAD) else fields.get(field)


def _names(fields: dict) -> list[str]:
    return [k for k in fields if k not in (EXTRA, UNREAD)] + [f"{EXTRA}.{k}" for k in fields.get(EXTRA) or {}]


def _key(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def field_words(field: str) -> str:
    return _WORDS.get(field) or field.removeprefix(f"{EXTRA}.").replace("_", " ")


def value_text(value: Any) -> str:
    """A delivered value as a person reads it, a quantity with its unit."""
    if isinstance(value, dict) and "value" in value:
        return f"{canonical_number(value['value'])} {value.get('unit') or ''}".strip()
    if isinstance(value, list):
        return " › ".join(str(v) for v in value)
    return str(value)


def _same(field: str, a: str, b: str) -> bool:
    """Whether two texts say the same value: "750 ml" and "0.75 l" do."""
    if field in QUANTITY_FIELDS:
        qa, qb = (parse_quantity(t, field_kind(field) or "", None) for t in (a, b))
        if qa.value is not None and qb.value is not None:
            return (qa.value, qa.unit) == (qb.value, qb.unit)
    return " ".join(a.casefold().split()) == " ".join(b.casefold().split())


# -- reported by a worker --------------------------------------------------------------------------------------
def report(conn: sqlite3.Connection, attempt: sqlite3.Row, doubt_id: str, field: str, likely: str, reason: str) -> dict:
    """A worker's doubt about a value its product was delivered with, as its task reads the data. The same value
    reported again stays one doubt: the later words stand until a person has judged it, and then the judgement does."""
    task = conn.execute("SELECT t.product_id, r.normalized FROM task t JOIN product_revision r ON "
                        "r.id = t.product_revision_id WHERE t.id = ?", (attempt["task_id"],)).fetchone()
    fields = json.loads(task["normalized"])
    field = field.strip()
    if not field.startswith(f"{EXTRA}.") and value_of(fields, field) is None and field in (fields.get(EXTRA) or {}):
        field = f"{EXTRA}.{field}"
    value = value_of(fields, field)
    if value is None:
        raise PrismError(f"“{field[:80]}” is no delivered field of this product: a missing value is estimated with assume, "
                         f"not doubted. Its fields: {', '.join(_names(fields))}.", code="doubt_invalid", status_code=400)
    known = conn.execute("SELECT * FROM product_doubt WHERE product_id = ? AND field = ? AND delivered = ?",
                         (task["product_id"], field, _key(value))).fetchone()
    if known is None:
        conn.execute(
            "INSERT INTO product_doubt (id, product_id, field, delivered, likely, reason, state, attempt_id, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, 'suspected', ?, ?)",
            (doubt_id, task["product_id"], field, _key(value), likely, reason, attempt["id"], now_iso()))
    elif known["state"] == SUSPECTED:
        conn.execute("UPDATE product_doubt SET likely = ?, reason = ?, attempt_id = ? WHERE id = ?",
                     (likely, reason, attempt["id"], known["id"]))
    row = conn.execute("SELECT * FROM product_doubt WHERE id = ?", (known["id"] if known else doubt_id,)).fetchone()
    return {"id": row["id"], "field": field, "delivered": value_text(value), "state": row["state"],
            "right_value": row["right_value"]}


# -- judged by a person ----------------------------------------------------------------------------------------
def judge(conn: sqlite3.Connection, portfolio_id: str, doubt_id: str, verdict: Verdict, right_value: str,
          by: str) -> None:
    """A person's judgement; it can be changed, and ``suspected`` takes it back. The right value is kept as they wrote
    it, for whoever corrects the list and for the next worker: nothing is calculated with it."""
    row = conn.execute("SELECT d.id FROM product_doubt d JOIN product p ON p.id = d.product_id WHERE d.id = ? AND "
                       "p.portfolio_id = ?", (doubt_id, portfolio_id)).fetchone()
    if row is None:
        raise PrismError("This doubt is no longer on record.", code="doubt_unknown", status_code=404)
    judged = verdict != SUSPECTED
    conn.execute("UPDATE product_doubt SET state = ?, right_value = ?, judged_at = ?, judged_by = ? WHERE id = ?",
                 (verdict, right_value.strip()[:MAX_LIKELY] if verdict == WRONG else "", now_iso() if judged else None,
                  by if judged else None, doubt_id))


def forget(conn: sqlite3.Connection, product_id: str, fields: list[str]) -> None:
    """A column no language model may see any more was taken out of these fields of the product (confidential.py): the
    doubts about them go, and so does every other whose texts the next worker would be told and which may quote it. Only
    a plain quantity ("750 ml") quotes nothing."""
    for r in conn.execute("SELECT * FROM product_doubt WHERE product_id = ?", (product_id,)).fetchall():
        kind = field_kind(r["field"]) if r["field"] in QUANTITY_FIELDS else None
        if r["field"] in fields or any(t and not (kind and parse_quantity(t, kind, None).value is not None)
                                       for t in (r["likely"], r["right_value"])):
            conn.execute("DELETE FROM product_doubt WHERE id = ?", (r["id"],))
        else:
            conn.execute("UPDATE product_doubt SET reason = '' WHERE id = ?", (r["id"],))


# -- read ---------------------------------------------------------------------------------------------------------
class Doubts:
    """The doubts of a portfolio's products (with ``only``: of these), asked with the data a result or a worker rests on:
    a model is measured by the revision it was built from, which may not be the current one."""

    def __init__(self, conn: sqlite3.Connection, portfolio_id: str, only: set[str] | None = None) -> None:
        some, args = "", [portfolio_id]
        if only is not None:
            some = " AND p.id IN (SELECT value FROM json_each(?))"
            args.append(json.dumps(sorted(only)))
        self._of: dict[str, list[sqlite3.Row]] = {}
        for r in conn.execute("SELECT d.* FROM product_doubt d JOIN product p ON p.id = d.product_id "
                              f"WHERE p.portfolio_id = ?{some} ORDER BY d.created_at", args):
            self._of.setdefault(r["product_id"], []).append(r)

    def products(self) -> list[str]:
        return list(self._of)

    def on(self, product_id: str, fields: dict | None, built_at: str | None = None) -> list[dict]:
        """The doubts about the values in these data. ``built_at``, when the attempt that built the model started: a
        judgement after it that differs from what the worker took as right is marked ``after_build`` — the model does
        not know it."""
        return [_shown(r, built_at) for r in self._of.get(product_id, ()) if fields
                and _key(value_of(fields, r["field"])) == r["delivered"]]

    def usable(self, product_id: str, fields: dict | None) -> tuple[dict, dict, str | None]:
        """The quantities a result may be put per (without those a person confirmed as wrong), the delivered ones, and
        what was left out, in words that end a sentence; None when nothing was."""
        delivered = quantities_in(fields)
        wrong = [d for d in self.on(product_id, fields) if d["state"] == WRONG and d["field"] in QUANTITY_FIELDS]
        if not wrong:
            return delivered, delivered, None
        out = {d["field"] for d in wrong}
        why = " and ".join(f"the delivered {d['field_words']}, {d['delivered']}," for d in wrong)
        return (quantities_in({k: v for k, v in (fields or {}).items() if k not in out}), delivered,
                f"{why} {'is' if len(wrong) == 1 else 'are'} confirmed wrong")


def basis_quantity(usable: dict, delivered: dict) -> dict | None:
    """The quantity a result is put per: the one the delivered data name first, unless it is confirmed wrong. No other
    takes its place then — the product would be compared at another basis than its family."""
    first = quantity_of(delivered)
    return first if first == quantity_of(usable) else None


def _shown(r: sqlite3.Row, built_at: str | None = None) -> dict:
    delivered = value_text(_load(r["delivered"]))
    told = r["right_value"] if r["state"] == WRONG else delivered if r["state"] == RIGHT else ""
    return {
        "id": r["id"], "product_id": r["product_id"], "field": r["field"], "field_words": field_words(r["field"]),
        "delivered": delivered, "likely": r["likely"], "reason": r["reason"], "state": r["state"],
        "right_value": r["right_value"], "created_at": r["created_at"], "judged_at": r["judged_at"],
        "after_build": bool(built_at and told and r["judged_at"] and r["judged_at"] > built_at
                            and not _same(r["field"], told, r["likely"]))}


def of_task(conn: sqlite3.Connection, portfolio_id: str, product_id: str, fields: dict) -> list[dict]:
    """What a worker is told: the judgements and open doubts on the data it is briefed with. Without the reasons: they
    are for the person who judges."""
    keep = ("field", "delivered", "likely", "state", "right_value")
    return [{k: d[k] for k in keep} for d in Doubts(conn, portfolio_id, {product_id}).on(product_id, fields)]


def listing(conn: sqlite3.Connection, portfolio_id: str) -> list[dict]:
    """Every doubt that holds for the data delivered last, with the product, the column and the cell as the list has it:
    to be judged first, then the confirmed ones, then those right as delivered. A product no longer in its list has
    nothing left to correct."""
    doubts = Doubts(conn, portfolio_id)
    out = []
    for product_id in doubts.products():
        p = conn.execute("SELECT p.external_key, p.family_key, p.delivery, r.raw, r.normalized, r.provenance FROM product p "
                         "JOIN product_revision r ON r.id = p.current_revision_id WHERE p.id = ?", (product_id,)).fetchone()
        if p is None or p["delivery"] == "missing":
            continue
        fields, provenance, raw = (json.loads(p[k]) for k in ("normalized", "provenance", "raw"))
        for d in doubts.on(product_id, fields):
            column = (provenance.get(d["field"]) or {}).get("column") or (
                d["field"][len(EXTRA) + 1:] if d["field"].startswith(f"{EXTRA}.") else "")
            cell = raw.get(column)
            out.append(d | {"key": p["external_key"], "name": fields.get("name"), "family": p["family_key"],
                            "column": column, "cell": "" if cell is None else str(cell)})
    order = (SUSPECTED, WRONG, RIGHT)
    return sorted(out, key=lambda d: (order.index(d["state"]), str(d["name"] or d["key"]).lower(), d["field"]))
