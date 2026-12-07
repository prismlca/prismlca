"""From a filter's tree to SQL, typed and three-valued; and running it with the security contract's time limit.

**Three values, after Kleene.** SQL's NULL already behaves so for scalars: a comparison with a missing value is
NULL, ``NULL AND FALSE`` is FALSE, ``NULL OR TRUE`` is TRUE, ``NOT NULL`` is NULL. A filter is therefore
translated, not interpreted, and a row whose answer is NULL is *unknown* — never a quiet no.

**List predicates** are the trap: a bare ``EXISTS`` is never unknown, and a comparison with NULL inside it drops
the item silently, so ``not inputs.any(material = "plastic")`` would pick a model that was never indexed as "free
of plastic". Each one is translated as

    CASE WHEN the collection is not complete for the row   THEN NULL
         WHEN EXISTS (an item that matches)                 THEN 1
         WHEN EXISTS (an item whose whole answer is unknown) THEN NULL
         ELSE 0 END

so missing evidence is never permission to change something, and rows of a model that changed since it was
indexed are no evidence at all — not even a match. An item is unknown only when its whole condition is: a known
false part makes it false, whatever else is missing.

**Security contract.** Field names only through the registry (fields.py); values only as bound parameters;
``contains`` escapes ``%`` and ``_``; the parser bounds length, depth and lists; a query runs at most
:data:`TIME_LIMIT_S` and is interrupted after that. Types are checked before any SQL exists: a mass is never
compared with a volume (no density is assumed), an enumeration only with its values.
"""
from __future__ import annotations

import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any

from prism_lca.errors import PrismError
from prism_lca.orchestration.model_index.fields import (
    BOOL,
    NUMBER,
    TEXT,
    Attr,
    Context,
    Function,
    ListPredicate,
    is_quantity,
)
from prism_lca.orchestration.model_index.filter import parser as p

TIME_LIMIT_S = 2.0
#: How many undecidable leaves a preview explains per row.
MAX_REASONS = 20


@dataclass
class Sql:
    sql: str
    params: list[Any]
    type: str
    values: tuple[str, ...] = ()


@dataclass
class Leaf:
    """A part of the expression that can be unknown, and why — to explain an undecidable row."""

    label: str
    reason: str
    null_sql: str
    params: list[Any]


@dataclass
class Compiled:
    sql: str
    params: list[Any]
    leaves: list[Leaf] = field(default_factory=list)
    #: What has to be filled on the connection before the SQL runs: (prepare, literal values) per function.
    prepares: list[tuple[Any, list[Any]]] = field(default_factory=list)

    def prepare(self, conn: sqlite3.Connection, ctx: Context) -> None:
        if ctx.prepare is not None:
            ctx.prepare(conn)
        for fn, values in self.prepares:
            fn(conn, values)


def _error(node: p.Node | None, message: str, hint: str | None = None) -> PrismError:
    return PrismError(message, code="filter_type", hint=hint, status_code=400,
                      details={"position": node.pos} if node is not None else None)


def _escape_like(value: str) -> str:
    return "%" + value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


class _Compiler:
    def __init__(self, ctx: Context) -> None:
        self.ctx = ctx
        self.leaves: list[Leaf] = []
        self.prepares: list[tuple[Any, list[Any]]] = []

    # -- fields ------------------------------------------------------------------------------------
    def _field(self, name: str, node: p.Node):  # noqa: ANN202 - one of the registry's kinds
        f = self.ctx.fields.get(name)
        if f is None:
            close = sorted(k for k in self.ctx.fields if k.split(".")[-1] == name.split(".")[-1])[:3]
            raise _error(node, f"Unknown field {name!r} for a {self.ctx.noun} filter.",
                         f"Did you mean {', '.join(close)}?" if close else
                         "The list of fields is shown beside the filter.")
        return f

    def _fmt(self, sql: str) -> str:
        return sql.replace("{model}", f"({self.ctx.model})")

    def _leaf(self, label: str, reason: str | None, sql: str, params: list[Any]) -> None:
        if reason and len(self.leaves) < MAX_REASONS:
            self.leaves.append(Leaf(label, reason, f"(({sql}) IS NULL)", list(params)))

    # -- expressions -------------------------------------------------------------------------------
    def expr(self, node: p.Node) -> Sql:
        if isinstance(node, p.BoolOp):
            parts = [self.boolean(i) for i in node.items]
            word = " AND " if node.op == "and" else " OR "
            return Sql("(" + word.join(x.sql for x in parts) + ")", [v for x in parts for v in x.params], BOOL)
        if isinstance(node, p.Not):
            inner = self.boolean(node.item)
            return Sql(f"(NOT {inner.sql})", inner.params, BOOL)
        if isinstance(node, p.IsUnknown):
            t = self.term(node.term)
            return Sql(f"(({t.sql}) IS {'NOT ' if node.negated else ''}NULL)", t.params, BOOL)
        if isinstance(node, p.Compare):
            return self.compare(node)
        return self.term(node)

    def boolean(self, node: p.Node) -> Sql:
        out = self.expr(node)
        if out.type != BOOL:
            what = node.dotted if isinstance(node, (p.Name, p.Call)) else "This part"
            raise _error(node, f"{what} is a {self._word(out.type)}, not a yes/no condition.",
                         "Compare it with a value, e.g. family = \"Shampoo\" or product.mass > 100 g.")
        return out

    @staticmethod
    def _word(kind: str) -> str:
        if is_quantity(kind):
            return kind.split(":", 1)[1]
        return {TEXT: "text", NUMBER: "number", BOOL: "yes/no value", "list": "list"}.get(kind, kind)

    # -- terms -------------------------------------------------------------------------------------
    def term(self, node: p.Node) -> Sql:
        if isinstance(node, p.Number):
            if node.unit:
                dimension, factor = p.UNITS[node.unit]
                return Sql("?", [node.value * factor], f"quantity:{dimension}")
            return Sql("?", [node.value], NUMBER)
        if isinstance(node, p.String):
            return Sql("?", [node.value], TEXT)
        if isinstance(node, p.ListLit):
            raise _error(node, "A list stands only after in, e.g. status in [\"accepted\", \"needs_review\"].")
        if isinstance(node, p.Name):
            f = self._field(node.dotted, node)
            if isinstance(f, ListPredicate):
                return self.list_predicate(node.dotted, f, (), node)
            if isinstance(f, Function):
                raise _error(node, f"{node.dotted} needs its argument: {node.dotted}(\"…\").")
            sql = self._fmt(f.sql)
            self._leaf(node.dotted, f.unknown, sql, [])
            return Sql(sql, [], f.type, f.values)
        if isinstance(node, p.Call):
            f = self._field(node.dotted, node)
            if isinstance(f, ListPredicate):
                return self.list_predicate(node.dotted, f, node.args, node)
            if isinstance(f, Function):
                return self.function(node, f)
            raise _error(node, f"{node.dotted} is a field, not a function: write it without parentheses.")
        raise _error(node, "This part cannot be read as a value.")

    def function(self, node: p.Call, f: Function) -> Sql:
        if len(node.args) != len(f.params) or any(a.name for a in node.args):
            sig = ", ".join(f'"{x}"' for x in f.params)
            raise _error(node, f"{node.dotted} takes {len(f.params)} value(s): {node.dotted}({sig}).")
        values = []
        for a in node.args:
            if not isinstance(a.value, (p.String, p.Number)) or (isinstance(a.value, p.Number) and a.value.unit):
                raise _error(a.value, f"{node.dotted} takes literal values in quotes.")
            values.append(a.value.value)
        sql, params = f.build(values)
        sql = self._fmt(sql)
        if f.prepare is not None:
            self.prepares.append((f.prepare, values))
        self._leaf(f"{node.dotted}({', '.join(repr(v) for v in values)})", f.unknown, sql, params)
        return Sql(sql, list(params), f.type)

    # -- comparisons -------------------------------------------------------------------------------
    def compare(self, node: p.Compare) -> Sql:
        left = self.term(node.left)
        if node.op == "in":
            if not isinstance(node.right, p.ListLit) or not node.right.items:
                raise _error(node.right, "in takes a list in brackets, e.g. [\"a\", \"b\"].")
            items = [self.term(i) for i in node.right.items]
            for item, raw in zip(items, node.right.items, strict=True):
                self._check(node, left, item, "=", raw)
            marks = ", ".join(i.sql for i in items)
            col = f"({left.sql}) COLLATE NOCASE" if left.type == TEXT else f"({left.sql})"
            return Sql(f"({col} IN ({marks}))", left.params + [v for i in items for v in i.params], BOOL)
        right = self.term(node.right)
        self._check(node, left, right, node.op, node.right)
        return Sql(*self._condition(left, node.op, right), BOOL)

    def _check(self, node: p.Node, left: Sql, right: Sql, op: str, raw: p.Node) -> None:
        if left.type == BOOL or right.type == BOOL:
            raise _error(node, "A yes/no condition stands on its own (or after not); it is not compared with a value.")
        if is_quantity(left.type) or is_quantity(right.type):
            if left.type != right.type:
                lw, rw = self._word(left.type), self._word(right.type)
                if NUMBER in (left.type, right.type):
                    raise _error(raw, f"This compares a {lw if is_quantity(left.type) else rw} with a plain number: "
                                      "write the number with its unit, e.g. 250 ml or 0.3 kg.")
                raise _error(node, f"A {lw} cannot be compared with a {rw}; no density or conversion is assumed.")
        elif left.type != right.type:
            raise _error(node, f"This compares a {self._word(left.type)} with a {self._word(right.type)}.")
        if op == "contains" and left.type != TEXT:
            raise _error(node, "contains works on text only.")
        if left.type == TEXT and op in ("<", "<=", ">", ">="):
            raise _error(node, f"Text is compared with =, != or contains, not with {op}.")
        allowed = left.values or right.values
        if allowed and isinstance(raw, p.String) and raw.value.lower() not in {v.lower() for v in allowed}:
            raise _error(raw, f"{raw.value!r} is not one of the values here: {', '.join(allowed)}.")

    @staticmethod
    def _condition(left: Sql, op: str, right: Sql) -> tuple[str, list[Any]]:
        if op == "contains":
            params = list(right.params)
            if right.sql == "?":
                params = [_escape_like(str(params[0]))]
                return f"(({left.sql}) LIKE ? ESCAPE '\\')", left.params + params
            return (f"(instr(lower({left.sql}), lower({right.sql})) > 0)", left.params + params)
        if left.type == TEXT:
            sql_op = "=" if op == "=" else "<>"
            return f"(({left.sql}) {sql_op} ({right.sql}) COLLATE NOCASE)", left.params + right.params
        sql_op = {"=": "=", "!=": "<>"}.get(op, op)
        return f"(({left.sql}) {sql_op} ({right.sql}))", left.params + right.params

    # -- list predicates ---------------------------------------------------------------------------
    def list_predicate(self, name: str, f: ListPredicate, args: tuple[p.Arg, ...], node: p.Node) -> Sql:
        conds: list[str] = []
        params: list[Any] = []
        for a in args:
            if a.name is None:
                raise _error(a.value, f"{name} takes named conditions, e.g. {name}({next(iter(f.attrs))}=\"…\").")
            attr = f.attrs.get(a.name)
            if attr is None:
                raise _error(a.value, f"{name} has no attribute {a.name!r}.", f"Attributes: {', '.join(f.attrs)}.")
            sql, ps = self._attr_condition(name, a, attr)
            conds.append(sql)
            params += ps
        where = " AND ".join(conds) or "1"
        items = self._fmt(f.items)
        complete = self._fmt(f.complete)
        # Completeness first: the rows of a model changed since it was indexed are no evidence either way.
        sql = (f"(CASE WHEN NOT ({complete}) THEN NULL WHEN EXISTS (SELECT 1 {items} AND ({where})) THEN 1 "
               f"WHEN EXISTS (SELECT 1 {items} AND ({where}) IS NULL) THEN NULL ELSE 0 END)")
        out = Sql(sql, params + params, BOOL)
        self._leaf(name, f.unknown, out.sql, out.params)
        return out

    def _attr_condition(self, name: str, a: p.Arg, attr: Attr) -> tuple[str, list[Any]]:
        if attr.choices is not None:
            if a.op != "=" or not isinstance(a.value, p.String) or a.value.value not in attr.choices:
                raise _error(a.value, f"{a.name} in {name} is one of: {', '.join(attr.choices)} (with =).")
            return attr.choices[a.value.value], []
        if a.op == "in":
            raise _error(a.value, f"Within {name}, use one condition per attribute; in is not supported here.")
        value = self.term(a.value)
        if value.sql != "?":
            raise _error(a.value, f"Conditions in {name} compare with a literal value.")
        col = Sql(attr.sql, [], attr.type)
        self._check(a.value, col, value, a.op or "=", a.value)
        if attr.prefix and a.op == "=":
            v = str(value.params[0])
            return f"(substr({attr.sql}, 1, ?) = ?)", [len(v), v]
        return self._condition(col, a.op or "=", value)


def compile_filter(text: str, ctx: Context) -> Compiled:
    """The filter as one SQL condition over the context's rows (1, 0 or NULL), its parameters and its leaves."""
    tree = p.parse(text)
    c = _Compiler(ctx)
    out = c.boolean(tree)
    return Compiled(out.sql, out.params, c.leaves, c.prepares)


# -- running -------------------------------------------------------------------------------------------
class _Clock:
    def __init__(self, limit: float) -> None:
        self.deadline = time.monotonic() + limit

    def __call__(self) -> int:
        return 1 if time.monotonic() > self.deadline else 0


def run(conn: sqlite3.Connection, sql: str, params: list[Any], limit: float = TIME_LIMIT_S) -> list[sqlite3.Row]:
    """A query under the time limit: interrupted, and refused with a sentence, when it takes longer."""
    conn.set_progress_handler(_Clock(limit), 2000)
    try:
        return conn.execute(sql, params).fetchall()
    except sqlite3.OperationalError as exc:
        if "interrupted" in str(exc):
            raise PrismError(f"The filter took longer than {limit:g} s and was stopped.", code="filter_timeout",
                             hint="Narrow it, e.g. by family or status, before list conditions.",
                             status_code=400) from exc
        raise
    finally:
        conn.set_progress_handler(None, 0)


def evaluate(conn: sqlite3.Connection, ctx: Context, text: str) -> dict:
    """Every row of the context with its answer — match, no or unknown — and, for an unknown one, which parts were
    unknown and why. ``ids`` are the matching rows, in the context's order."""
    compiled = compile_filter(text, ctx)
    compiled.prepare(conn, ctx)
    leaf_cols = "".join(f", {leaf.null_sql} AS u{i}" for i, leaf in enumerate(compiled.leaves))
    sql = (f"SELECT {ctx.row_id} AS id, {ctx.label} AS label, "
           f"CASE WHEN ({compiled.sql}) THEN 'match' WHEN NOT ({compiled.sql}) THEN 'no' ELSE 'unknown' END AS verdict"
           f"{leaf_cols} {ctx.base}")
    params = compiled.params + compiled.params + [v for leaf in compiled.leaves for v in leaf.params] + ctx.base_params
    rows = run(conn, sql, params)
    counts = {"match": 0, "no": 0, "unknown": 0}
    ids: list[str] = []
    unknown: list[dict] = []
    for r in rows:
        counts[r["verdict"]] += 1
        if r["verdict"] == "match":
            ids.append(r["id"])
        elif r["verdict"] == "unknown":
            reasons = sorted({f"{leaf.label}: {leaf.reason}" for i, leaf in enumerate(compiled.leaves) if r[f"u{i}"]})
            unknown.append({"id": r["id"], "label": r["label"], "reasons": reasons})
    return {"counts": counts, "ids": ids, "unknown": unknown}
