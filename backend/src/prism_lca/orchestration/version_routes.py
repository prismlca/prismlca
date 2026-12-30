"""Routes of a portfolio's versions: saving one (versions.py), looking at it (version_view.py) and comparing it
(version_compare.py). None of them writes a model: opening a stored one as a copy is the core's
(``/databases/foreground/from-archive``), which gets it from here packed."""
from __future__ import annotations

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field

from prism_lca.engine import reservation
from prism_lca.orchestration import version_compare, version_view, versions
from prism_lca.orchestration.deps import DEPENDENCIES

router = APIRouter(prefix="/orchestration", tags=["orchestration"], dependencies=DEPENDENCIES)


class VersionBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    note: str = Field(default="", max_length=versions.MAX_NOTE)


@router.get("/portfolios/{portfolio_id}/versions", summary="A portfolio's versions, and whether it changed since the last")
def list_versions(portfolio_id: str) -> dict:
    return versions.listing(portfolio_id)


@router.post("/portfolios/{portfolio_id}/versions", summary="Save the portfolio as it is now as a version")
def save_version(portfolio_id: str, body: VersionBody) -> dict:
    return versions.save(portfolio_id, body.name, body.note)


@router.get("/versions/progress", summary="How far a version being saved has come")
def save_progress() -> dict:
    return versions.progress()


@router.post("/versions/{version_id}", summary="Rename a version or change its note")
def edit_version(version_id: str, body: VersionBody) -> dict:
    with reservation.checked_write("changing the orchestration data"):
        return versions.edit(version_id, body.name, body.note)


@router.post("/versions/{version_id}/delete", summary="Delete a version (no model is touched)")
def delete_version(version_id: str) -> dict:
    with reservation.checked_write("changing the orchestration data"):
        return versions.delete(version_id)


@router.get("/versions/{version_id}", summary="One page of a version's products and results")
def version_table(
    version_id: str,
    q: str | None = Query(default=None, max_length=200),
    family: str | None = Query(default=None, max_length=200),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=version_view.MAX_PAGE),
) -> dict:
    return version_view.table(version_id, q=q, family=family, offset=offset, limit=limit)


@router.get("/versions/{version_id}/products/{product_id}", summary="A product as a version holds it, with its model")
def version_product(version_id: str, product_id: str) -> dict:
    return version_view.product(version_id, product_id)


@router.get("/versions/{version_id}/products/{product_id}/model",
            summary="The stored model of a product, packed, for the core to write a copy from")
def version_model(version_id: str, product_id: str) -> dict:
    return version_view.packed_model(version_id, product_id)


@router.get("/versions/{version_id}/compare", summary="Compare a version with another, or with today")
def compare_version(version_id: str, other: str = Query(default=version_compare.TODAY, max_length=80)) -> dict:
    return version_compare.compare(version_id, other)


@router.get("/comparisons/{comparison_id}", summary="One page of a comparison made before")
def comparison_page(
    comparison_id: str,
    q: str | None = Query(default=None, max_length=200),
    everything: bool = False,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=version_compare.MAX_PAGE),
) -> dict:
    return version_compare.page(comparison_id, q=q, everything=everything, offset=offset, limit=limit)
