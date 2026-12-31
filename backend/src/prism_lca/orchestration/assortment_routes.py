"""Routes of the assortment's footprint (assortment.py) and its export. Both answers hold sales figures or what they
can be worked out from: the page shows them to a person, and nothing that writes a prompt or answers a tool may ask."""
from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Query

from prism_lca.orchestration import assortment, assortment_chart, assortment_export
from prism_lca.orchestration.deps import DEPENDENCIES

router = APIRouter(prefix="/orchestration", tags=["orchestration"], dependencies=DEPENDENCIES)


@router.get("/portfolios/{portfolio_id}/assortment", summary="The footprint of everything sold, one node of the tree")
def assortment_view(
    portfolio_id: str,
    node: str | None = Query(default=None, max_length=80),
    method: str | None = Query(default=None, max_length=2000),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=assortment.MAX_PAGE),
    each: bool = Query(default=False),
) -> dict:
    """``node=none``: the products without a place; ``method``: an indicator's key, else the lead indicator; ``each``:
    one piece of each product in the place of the units sold."""
    return assortment.view(portfolio_id, node=node, method=method, offset=offset, limit=limit, each=each)


@router.get("/portfolios/{portfolio_id}/assortment/chart", summary="Everything below one node of the tree, for the charts")
def assortment_chart_data(
    portfolio_id: str,
    node: str | None = Query(default=None, max_length=80),
    method: str | None = Query(default=None, max_length=2000),
    each: bool = Query(default=False),
) -> dict:
    return assortment_chart.chart(portfolio_id, node=node, method=method, each=each)


@router.get("/portfolios/{portfolio_id}/assortment/export", summary="The assortment's footprint as XLSX or CSV (base64)")
def assortment_export_file(portfolio_id: str, format: Literal["xlsx", "csv"] = "xlsx",  # noqa: A002 - query name
                           method: str | None = Query(default=None, max_length=2000)) -> dict:
    return assortment_export.export_file(portfolio_id, format, method)
