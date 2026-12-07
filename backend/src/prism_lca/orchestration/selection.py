"""Which products of a portfolio a filter selects: the preview a person sees while writing it, and the list a
work order's dry run starts from.

A filter that reads the models (``inputs.any``, ``tags.any``, ``result``) first brings the index of the bound
models up to date (model_index/index.py): a model changed since its last indexing would otherwise be *unknown*
for every list condition. A filter over product fields alone leaves the models unread.
"""
from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any

from prism_lca.errors import PrismError
from prism_lca.orchestration import filter_fields, store
from prism_lca.orchestration.model_index import index
from prism_lca.orchestration.model_index.fields import describe
from prism_lca.orchestration.model_index.filter import compile as fc

#: How many matching products a preview lists by name; the counts are always complete.
PREVIEW_ROWS = 200
#: How long one preview may spend comparing models with their index. A preview runs while a person types. A model
#: whose stamp still holds costs a tenth of a millisecond (ten thousand fit), but one that changed is read, about
#: 20 ms each — after a work order changed a thousand, more than fits. So a preview compares what fits and says how
#: many are left, and the editor asks again until none are — the dry run compares every model whatever the
#: previews did.
PREVIEW_BUDGET_S = 2.0
#: A model the index compared this recently is taken as it is by a preview. Without it each preview would compare
#: the models its budget allows and count all others as still to go, so with more models than fit the editor would
#: ask forever; with it the previews work through the models once and then answer at once. A model a run published
#: since is compared all the same (publishing marks it changed), and the dry run compares every model.
PREVIEW_FRESH_S = 600


def bound_models(conn: Any, portfolio_id: str) -> list[str]:
    return [r[0] for r in conn.execute(
        "SELECT b.database FROM binding b JOIN product p ON p.id = b.product_id "
        "WHERE p.portfolio_id = ? AND b.state != 'deleted' ORDER BY b.database", (portfolio_id,))]


def _reads_models(compiled: fc.Compiled) -> bool:
    return "idx_" in compiled.sql


def select(portfolio_id: str, text: str, *, budget_s: float | None = None, checked_since: str | None = None) -> dict:
    """The filter over the portfolio's products: counts, matching ids in order, the undecidable ones with their
    reasons, and what the index refresh did (``index.unchecked``: models left uncompared within ``budget_s``;
    one compared at or after ``checked_since`` is not compared again)."""
    if not text.strip():
        raise PrismError("Write a filter first, e.g. family = \"Shampoo\".", code="filter_syntax", status_code=400)
    ctx = filter_fields.product_context(portfolio_id)
    compiled = fc.compile_filter(text, ctx)  # a mistake is answered before any model is read
    refreshed: dict[str, Any] = {"fresh": 0, "reindexed": 0, "unchecked": 0, "failed": []}
    if _reads_models(compiled):
        with store.reading() as conn:
            models = bound_models(conn, portfolio_id) if conn is not None else []
        refreshed = index.refresh(models, budget_s=budget_s, checked_since=checked_since)
    with store.reading() as conn:
        if conn is None:
            return {"counts": {"match": 0, "no": 0, "unknown": 0}, "ids": [], "unknown": [], "index": refreshed}
        if conn.execute("SELECT 1 FROM portfolio WHERE id = ?", (portfolio_id,)).fetchone() is None:
            raise PrismError("This portfolio no longer exists.", code="portfolio_not_found", status_code=404)
        out = fc.evaluate(conn, ctx, text)
    out["index"] = refreshed
    return out


def preview(portfolio_id: str, text: str) -> dict:
    """What :func:`select` found within :data:`PREVIEW_BUDGET_S`, with the first matches by name for the editor."""
    since = (datetime.now(UTC) - timedelta(seconds=PREVIEW_FRESH_S)).isoformat()
    out = select(portfolio_id, text, budget_s=PREVIEW_BUDGET_S, checked_since=since)
    shown = out["ids"][:PREVIEW_ROWS]
    names: dict[str, dict] = {}
    with store.reading() as conn:
        if conn is not None and shown:
            marks = ",".join("?" * len(shown))
            for r in conn.execute(
                f"SELECT p.id, COALESCE(json_extract(pr.normalized, '$.name'), p.external_key) AS name, "
                f"p.family_key, b.database FROM product p LEFT JOIN product_revision pr ON pr.id = p.current_revision_id "
                f"LEFT JOIN binding b ON b.product_id = p.id AND b.state != 'deleted' WHERE p.id IN ({marks})", shown):
                names[r["id"]] = {"id": r["id"], "name": r["name"], "family": r["family_key"], "model": r["database"]}
    out["matches"] = [names[i] for i in shown if i in names]
    out["unknown"] = out["unknown"][:PREVIEW_ROWS]
    return out


def fields() -> list[dict]:
    """The fields a product filter may use, for the editor and for a model proposing a filter."""
    return describe(filter_fields.product_context(""))
