"""Routes of the product photos (photos.py): what there is to fetch and from which servers, taking a fetched photo or
the reason there is none, and a product's saved photo.

The backend never fetches one itself: these routes only hand out addresses and take the picture the main process made."""
from __future__ import annotations

import base64
import binascii

from fastapi import APIRouter
from pydantic import BaseModel, Field

from prism_lca.errors import PrismError
from prism_lca.orchestration import photos, store
from prism_lca.orchestration.deps import DEPENDENCIES
from prism_lca.orchestration.portfolios import check_portfolio

router = APIRouter(prefix="/orchestration", tags=["orchestration"], dependencies=DEPENDENCIES)


class SaveBody(BaseModel):
    #: The JPEG the main process encoded, base64, without a data-URL prefix.
    data_b64: str = Field(max_length=photos.MAX_BYTES * 4 // 3 + 4)
    #: The hash and type of what the server sent.
    source_sha256: str = Field(max_length=64)
    source_type: str = Field(max_length=40)


class FailBody(BaseModel):
    reason: str = Field(min_length=1, max_length=1000)


@router.get("/portfolios/{portfolio_id}/photos", summary="The portfolio's product photos: saved, to fetch, and from where")
def overview(portfolio_id: str) -> dict:
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        return photos.overview(conn, portfolio_id)


@router.put("/photos/{photo_id}", summary="Keep a fetched product photo")
def save(photo_id: str, body: SaveBody) -> dict:
    try:
        data = base64.b64decode(body.data_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise PrismError("The photo did not arrive whole.", code="photo_invalid") from exc
    return photos.save(photo_id, data, body.source_sha256, body.source_type)


@router.post("/photos/{photo_id}/failed", summary="Say why a product photo could not be fetched")
def failed(photo_id: str, body: FailBody) -> dict:
    return photos.fail(photo_id, body.reason)


@router.get("/products/{product_id}/photo", summary="A product's saved photo, base64")
def of_product(product_id: str) -> dict:
    saved, data = photos.read(product_id)
    return {**saved, "data_b64": base64.b64encode(data).decode("ascii")}
