"""The field registry of the filter language: what a name means, its type, where its value comes from, and why it
can be unknown.

A **context** is what a filter selects among — models, a model's processes, or (registered by the orchestration)
products — given as the SQL its rows come from, the expression of each row's model, and its fields. A field is
one of three kinds:

- a **scalar** (``product.mass``, ``process.name``): one SQL expression per row, NULL when unknown;
- a **function** (``result("…")``, ``uses_knowledge("K-0042")``): literal arguments turned into an expression;
- a **list predicate** (``inputs.any(…)``, ``tags.any(…)``): whether some item of a collection matches named
  conditions on its attributes. Its answer is unknown when the collection is not complete for the row or an item
  could match but has an attribute that is unknown — never false for want of evidence (compile.py).

Every SQL text here is fixed by the code; a filter only ever chooses among these names, and its values are bound
as parameters. ``{model}`` in a text stands for the row's model expression of the context it is used in.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

# -- types ---------------------------------------------------------------------------------------------
TEXT, NUMBER, BOOL = "text", "number", "bool"


def quantity(dimension: str) -> str:
    """A quantity of one dimension, compared in the dimension's base unit (filter/parser.py ``UNITS``)."""
    return f"quantity:{dimension}"


def is_quantity(kind: str) -> bool:
    return kind.startswith("quantity:")


@dataclass(frozen=True)
class Scalar:
    type: str
    sql: str
    help: str
    #: Why the value can be missing for a row (shown beside an undecidable row); None: never unknown.
    unknown: str | None = None
    #: The allowed values of an enumeration (type stays TEXT).
    values: tuple[str, ...] = ()


@dataclass(frozen=True)
class Function:
    type: str
    #: The literal arguments, by name (documentation and arity).
    params: tuple[str, ...]
    #: Literal values → (SQL, parameters).
    build: Callable[[list[Any]], tuple[str, list[Any]]]
    help: str
    unknown: str | None = None
    #: Fills what the built SQL reads (a temporary table), on the filter's connection, from the same values.
    prepare: Callable[[sqlite3.Connection, list[Any]], None] | None = None


@dataclass(frozen=True)
class Attr:
    """An attribute of a list predicate's items, over the item alias ``it``."""

    type: str
    sql: str
    help: str
    #: ``=`` matches every value that starts with the given one (hierarchical codes such as CPC).
    prefix: bool = False
    #: A closed choice whose value is a condition, not a comparison (``scope``): value → SQL over ``it``.
    choices: dict[str, str] | None = None


@dataclass(frozen=True)
class ListPredicate:
    #: ``FROM … WHERE …`` of the items that belong to the row (conditions are appended with AND).
    items: str
    #: When the collection is complete for the row (SQL, never NULL).
    complete: str
    attrs: dict[str, Attr]
    help: str
    unknown: str


Field = Scalar | Function | ListPredicate


@dataclass
class Context:
    """What a filter selects among."""

    name: str
    #: ``FROM … [WHERE …]`` of the rows, with ``?`` placeholders for ``base_params``.
    base: str
    base_params: list[Any]
    row_id: str
    label: str
    #: The SQL expression of a row's model name (NULL for a row without a model).
    model: str
    fields: dict[str, Field]
    #: Fills temporary tables a field reads, on the connection the filter runs on.
    prepare: Callable[[sqlite3.Connection], None] | None = None
    #: Word for a row in sentences ("product", "model", "process").
    noun: str = "row"
    extra: dict[str, Any] = field(default_factory=dict)


# -- the model's own fields ----------------------------------------------------------------------------
#: Complete: the model is indexed, and not changed since (a refresh says so, index.py).
INDEXED = "EXISTS (SELECT 1 FROM idx_model im WHERE im.model = {model} AND im.stale = 0)"
NOT_INDEXED = "not indexed since its last change"


def _input_attrs() -> dict[str, Attr]:
    return {
        "scope": Attr(TEXT, "", "reference: inputs of the reference process; boundary: every input from outside the model",
                      choices={"reference": "it.is_reference = 1", "boundary": "it.boundary = 1"}),
        "name": Attr(TEXT, "it.input_name", "the input dataset's name"),
        "product": Attr(TEXT, "it.input_product", "the input dataset's reference product"),
        "location": Attr(TEXT, "it.input_location", "the input dataset's location code"),
        "database": Attr(TEXT, "it.input_db", "the database the input comes from"),
        "code": Attr(TEXT, "it.input_code", "the input dataset's code"),
        "cpc": Attr(TEXT, "it.cpc", "the input's CPC code; = matches every code that starts with it", prefix=True),
        "material": Attr(TEXT, "it.material", "material class from the CPC code (plastic, metal, paper, glass, …)"),
        "unit": Attr(TEXT, "it.unit", "the exchange's unit"),
        "amount": Attr(NUMBER, "it.amount", "the exchange's amount"),
    }


def _tag_attrs() -> dict[str, Attr]:
    return {
        "dimension": Attr(TEXT, "it.dimension", "the tag group, e.g. phase"),
        "value": Attr(TEXT, "it.value", "the tag's value"),
    }


#: The methods a ``result("…")`` names, with their hash as they are now (filled by :func:`_prepare_methods`).
_FRESH = "temp.fresh_method"


def _label_match(column: str) -> str:
    """A method label: its parts joined with ", " (case ignored), or the stored JSON as it is."""
    return (f"((SELECT group_concat(j.value, ', ') FROM json_each({column}) j) = ? COLLATE NOCASE "
            f"OR {column} = ?)")


def _method_result(args: list[Any]) -> tuple[str, list[Any]]:
    """``result("IPCC 2021, climate change, GWP100")``: the model's current result for that method — only while
    it was computed on the model as it is (its model hash is the index's) and with the method as it is (its
    method hash is today's). Anything else is unknown, never an old number."""
    sql = (
        "(SELECT r.score FROM idx_result r JOIN idx_model im ON im.model = r.model "
        f"JOIN {_FRESH} fm ON fm.method = r.method AND fm.hash = r.method_hash "
        "WHERE r.model = {model} AND r.scenario = '' AND im.stale = 0 AND r.model_hash = im.fingerprint "
        f"AND {_label_match('r.method')} ORDER BY r.computed_at DESC LIMIT 1)"
    )
    return sql, [str(args[0]), str(args[0])]


def _prepare_methods(conn: sqlite3.Connection, args: list[Any]) -> None:
    """Today's hash of every stored method the label names (usually one), for :func:`_method_result`."""
    from prism_lca.engine import model_fingerprint

    conn.execute("CREATE TEMP TABLE IF NOT EXISTS fresh_method (method TEXT PRIMARY KEY, hash TEXT)")
    label = str(args[0])
    stored = [r[0] for r in conn.execute(
        f"SELECT DISTINCT r.method FROM idx_result r WHERE {_label_match('r.method')}", (label, label))]
    for method in stored:
        if conn.execute(f"SELECT 1 FROM {_FRESH} WHERE method = ?", (method,)).fetchone():
            continue
        try:
            digest = model_fingerprint.methods_digest([tuple(json.loads(method))])
        except Exception:  # noqa: BLE001 - a method gone from the workspace has no hash: its results are unknown
            digest = None
        conn.execute(f"INSERT OR REPLACE INTO {_FRESH} (method, hash) VALUES (?, ?)", (method, digest))


def model_fields() -> dict[str, Field]:
    """The fields every model has, from the index. Used in every context whose rows have a model."""
    return {
        "model.name": Scalar(TEXT, "{model}", "the model's name", unknown="no model"),
        "inputs.any": ListPredicate(
            "FROM idx_input it WHERE it.model = {model}", INDEXED, _input_attrs(),
            "whether some technosphere input of the model matches, e.g. inputs.any(scope=\"boundary\", material=\"plastic\")",
            NOT_INDEXED,
        ),
        "tags.any": ListPredicate(
            "FROM idx_tag it WHERE it.model = {model}", INDEXED, _tag_attrs(),
            "whether some process of the model carries the tag, e.g. tags.any(dimension=\"phase\", value=\"use\")",
            NOT_INDEXED,
        ),
        "result": Function(NUMBER, ("method",), _method_result,
                           "the model's current result for a method, its parts joined with \", \"",
                           unknown="no result for this method on the model as it is", prepare=_prepare_methods),
    }


def model_context() -> Context:
    """Every indexed model of the workspace."""
    return Context(
        name="models", base="FROM idx_model m", base_params=[], row_id="m.model", label="m.model",
        model="m.model", fields=model_fields(), noun="model",
    )


def process_context(model: str) -> Context:
    """The processes of one model, as indexed — what a work order's exceptions are tested against."""
    fields: dict[str, Field] = {
        "process.name": Scalar(TEXT, "ip.name", "the process's name", unknown="the process has no name"),
        "process.code": Scalar(TEXT, "ip.code", "the process's code"),
        "process.location": Scalar(TEXT, "ip.location", "the process's location", unknown="no location"),
        "process.unit": Scalar(TEXT, "ip.unit", "the process's unit", unknown="no unit"),
        "process.cpc": Scalar(TEXT, "ip.cpc", "the process's CPC code", unknown="no CPC code"),
        "process.is_reference": Scalar(BOOL, "ip.is_reference", "whether it is the model's reference process"),
        "process.tags.any": ListPredicate(
            "FROM idx_tag it WHERE it.model = ip.model AND it.process_code = ip.code", INDEXED.format(model="ip.model"),
            _tag_attrs(), "whether the process carries the tag", NOT_INDEXED,
        ),
        "process.inputs.any": ListPredicate(
            "FROM idx_input it WHERE it.model = ip.model AND it.process_code = ip.code", INDEXED.format(model="ip.model"),
            _input_attrs(), "whether some input of the process matches", NOT_INDEXED,
        ),
    }
    return Context(
        name="processes", base="FROM idx_process ip WHERE ip.model = ?", base_params=[model], row_id="ip.code",
        label="ip.name", model="ip.model", fields=fields, noun="process",
    )


def describe(context: Context) -> list[dict]:
    """The context's fields as a list a person (or a model proposing an expression) reads."""
    out = []
    for name, f in sorted(context.fields.items()):
        item: dict[str, Any] = {"name": name, "help": f.help}
        if isinstance(f, ListPredicate):
            item.update(kind="list", attributes={k: a.help for k, a in f.attrs.items()},
                        choices={k: sorted(a.choices) for k, a in f.attrs.items() if a.choices})
        elif isinstance(f, Function):
            item.update(kind="function", type=f.type, params=list(f.params))
        else:
            item.update(kind="field", type=f.type)
            if f.values:
                item["values"] = list(f.values)
        out.append(item)
    return out
