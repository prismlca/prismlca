"""The product context of the filter language: what a work order selects among, and the product's fields.

The model index (model_index/) knows models only. This module registers what the orchestration adds on top: the
products of one portfolio, each with the model bound to it (if any), and the fields that come from the product
data, the tree, the binding, the review and the knowledge base. The model's own fields (``inputs.any``,
``tags.any``, ``result``) are the index's, reached through the bound model.

What is unknown here, and why, is part of each field: a quantity the product list did not deliver, a review
signal of a product whose model is not published, a product not yet placed in the tree. Nothing is guessed — a
missing value is NULL, so a filter answers *unknown* for it (model_index/filter/compile.py).
"""
from __future__ import annotations

import sqlite3

from prism_lca.orchestration import knowledge_seen, review
from prism_lca.orchestration.model_index.fields import (
    BOOL,
    NUMBER,
    TEXT,
    Attr,
    Context,
    Field,
    Function,
    ListPredicate,
    Scalar,
    model_fields,
    quantity,
)

#: The binding states a filter can name (``status``), plus ``no_model`` for a product without a live binding.
STATUSES = ("no_model", "incomplete", "needs_review", "accepted", "stale")
LIGHTS = ("green", "yellow", "red")

_BASE = (
    "FROM product p LEFT JOIN product_revision pr ON pr.id = p.current_revision_id "
    "LEFT JOIN binding b ON b.product_id = p.id AND b.state != 'deleted' WHERE p.portfolio_id = ?"
)
_REVIEW = "temp.filter_review"
_NOT_PUBLISHED = "the model is not published, so it has no review signals"


def _text(path: str) -> str:
    return f"json_extract(pr.normalized, '$.{path}')"


def _quantity_sql(field: str, unit: str) -> str:
    """A quantity of the product data in its base unit (normalize.py keeps mass in kg, volume in l, area in m², length
    in m)."""
    return (f"(CASE WHEN json_extract(pr.normalized, '$.{field}.unit') = '{unit}' "
            f"THEN json_extract(pr.normalized, '$.{field}.value') END)")


def _product_field(args: list) -> tuple[str, list]:
    """``product.field("brand")``: any field of the product data, also one an import kept as an extra column."""
    return "json_extract(pr.normalized, ?)", ['$."' + str(args[0]).replace('"', '') + '"']


def _descendant_of(args: list) -> tuple[str, list]:
    """Whether the product sits in the tree node of that name or anywhere below it."""
    return ("(CASE WHEN p.node_id IS NULL THEN NULL ELSE EXISTS ("
            "WITH RECURSIVE up(id, parent_id, name) AS ("
            "SELECT id, parent_id, name FROM tree_node WHERE id = p.node_id "
            "UNION ALL SELECT t.id, t.parent_id, t.name FROM tree_node t JOIN up ON t.id = up.parent_id) "
            "SELECT 1 FROM up WHERE up.name = ? COLLATE NOCASE) END)"), [str(args[0])]


def _uses_knowledge(args: list) -> tuple[str, list]:
    """Whether the model bound to the product applied that knowledge entry (any version)."""
    return ("(CASE WHEN b.id IS NULL THEN NULL ELSE EXISTS (SELECT 1 FROM knowledge_use ku "
            "WHERE ku.binding_id = b.id AND ku.knowledge_id = ? COLLATE NOCASE) END)"), [str(args[0])]


def _assumption_attrs() -> dict[str, Attr]:
    return {
        "statement": Attr(TEXT, "it.statement", "what the worker assumed, in words"),
        "kind": Attr(TEXT, "json_extract(it.target, '$.kind')", "what it is about: exchange, parameter, process"),
        "knowledge": Attr(TEXT, "json_extract(it.body, '$.knowledge_id')", "the knowledge entry it rests on"),
    }


def product_fields() -> dict[str, Field]:
    fields: dict[str, Field] = {
        "product.name": Scalar(TEXT, _text("name"), "the product's name", unknown="no name in the product data"),
        "product.brand": Scalar(TEXT, _text("brand"), "the brand", unknown="no brand in the product data"),
        "product.key": Scalar(TEXT, "p.external_key", "the product's key (article number)"),
        "product.materials": Scalar(TEXT, _text("materials"), "the materials column as delivered",
                                    unknown="no materials in the product data"),
        "product.packaging": Scalar(TEXT, _text("packaging"), "the packaging column as delivered",
                                    unknown="no packaging in the product data"),
        "product.origin_country": Scalar(TEXT, _text("origin_country"), "the country of origin",
                                         unknown="no origin in the product data"),
        "product.mass": Scalar(quantity("mass"), _quantity_sql("mass_net", "kg"), "net mass, e.g. product.mass > 100 g",
                               unknown="mass not delivered"),
        "product.gross_mass": Scalar(quantity("mass"), _quantity_sql("mass_gross", "kg"), "gross mass",
                                     unknown="gross mass not delivered"),
        "product.volume": Scalar(quantity("volume"), _quantity_sql("volume", "l"), "volume, e.g. product.volume >= 250 ml",
                                 unknown="volume not delivered"),
        "product.area": Scalar(quantity("area"), _quantity_sql("area", "m²"), "area, e.g. product.area >= 2 m2",
                               unknown="area not delivered"),
        "product.length": Scalar(quantity("length"), _quantity_sql("length", "m"), "length, e.g. product.length > 20 m",
                                 unknown="length not delivered"),
        "product.field": Function(TEXT, ("field",), _product_field,
                                  "any field of the product data by its name, e.g. product.field(\"gtin\")",
                                  unknown="the field is not in the product data"),
        "family": Scalar(TEXT, "p.family_key", "the product family", unknown="no family yet"),
        "status": Scalar(TEXT, "(CASE WHEN b.id IS NULL THEN 'no_model' ELSE b.state END)",
                         "the model's state: " + ", ".join(STATUSES), values=STATUSES),
        "source_changed": Scalar(BOOL, "(CASE WHEN b.id IS NULL THEN NULL "
                                       "ELSE COALESCE(p.current_revision_id <> b.product_revision_id, 0) END)",
                                 "whether the product data changed since its model was built",
                                 unknown="no model yet"),
        "portfolio.descendant_of": Function(BOOL, ("node",), _descendant_of,
                                            "whether the product sits in that tree node or below it",
                                            unknown="the product is not placed in the tree yet"),
        "unchecked_knowledge": Scalar(BOOL, "(CASE WHEN b.id IS NULL OR b.attempt_id IS NULL THEN NULL ELSE EXISTS ("
                                            f"SELECT 1 FROM knowledge k WHERE {knowledge_seen.OPEN}) END)",
                                      "whether a knowledge entry for its family, or for all families, holds in a "
                                      "version its model has not seen, and no contradiction it reported of it is open",
                                      unknown="the model is not published"),
        "uses_knowledge": Function(BOOL, ("entry",), _uses_knowledge,
                                   "whether its model applied that knowledge entry, e.g. uses_knowledge(\"K-0042\")",
                                   unknown="no model yet"),
        # Only the assumptions that still stand: not replaced, not dropped, and an inherited one not yet adapted
        # (as precedents.py reads a model's assumptions).
        "assumptions.any": ListPredicate(
            "FROM assumption it JOIN task t ON t.id = it.task_id WHERE t.binding_id = b.id "
            "AND (it.inherited_from IS NULL OR it.state = 'pending') "
            "AND json_extract(it.body, '$.adapted_as') IS NULL AND json_extract(it.body, '$.dropped') IS NULL",
            "b.id IS NOT NULL", _assumption_attrs(),
            "whether its model rests on such an assumption, e.g. assumptions.any(statement contains \"density\")",
            "no model yet",
        ),
        "light": Scalar(TEXT, f"(SELECT fr.light FROM {_REVIEW} fr WHERE fr.product_id = p.id)",
                        "the review light: green, yellow, red", unknown=_NOT_PUBLISHED, values=LIGHTS),
        "priority": Scalar(NUMBER, f"(SELECT fr.priority FROM {_REVIEW} fr WHERE fr.product_id = p.id)",
                           "the review priority, 0 to 100", unknown=_NOT_PUBLISHED),
        "self_score": Scalar(NUMBER, f"(SELECT fr.self_score FROM {_REVIEW} fr WHERE fr.product_id = p.id)",
                             "how sure the worker was, 0 to 100", unknown="no self-assessment for the model"),
    }
    fields.update(model_fields())
    return fields


def _prepare_review(portfolio_id: str):  # noqa: ANN202 - a closure over the portfolio
    def prepare(conn: sqlite3.Connection) -> None:
        conn.execute("CREATE TEMP TABLE IF NOT EXISTS filter_review "
                     "(product_id TEXT PRIMARY KEY, light TEXT, priority REAL, self_score REAL)")
        conn.execute(f"DELETE FROM {_REVIEW}")
        for e in review.evaluate(conn, portfolio_id)["entries"]:
            if e.get("kind") in ("published", "attention") or e.get("self_score") is not None:
                conn.execute(f"INSERT OR REPLACE INTO {_REVIEW} VALUES (?, ?, ?, ?)",
                             (e["product_id"], e.get("light"), e.get("priority"), e.get("self_score")))
    return prepare


def product_context(portfolio_id: str) -> Context:
    """The products of one portfolio, each with its live binding's model (NULL for a product without one)."""
    return Context(
        name="products", base=_BASE, base_params=[portfolio_id], row_id="p.id",
        label="COALESCE(json_extract(pr.normalized, '$.name'), p.external_key)",
        model="b.database",
        fields=product_fields(), prepare=_prepare_review(portfolio_id), noun="product",
    )
