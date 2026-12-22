"""``/api/v1/orchestration`` — the orchestration mode's routes, all of them reading or writing its own file.

Nothing here writes a model, a chat, a study or the audit log. Two routes remove anything outside a portfolio's
rows, both inside ``prism_meta/orchestration/`` alone: ``/data/remove`` the whole folder, and ``/storage/free`` the
files its rules let go (storage.py) — never a row.
"""
from __future__ import annotations

import base64
import binascii
from typing import Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field

from prism_lca.engine import reservation
from prism_lca.errors import PrismError
from prism_lca.orchestration import classify, importer, portfolios, profile, storage, store
from prism_lca.orchestration.deps import DEPENDENCIES
from prism_lca.orchestration.portfolios import check_portfolio

router = APIRouter(prefix="/orchestration", tags=["orchestration"], dependencies=DEPENDENCIES)


def _backgrounds(request: Request) -> list[str]:
    return [d.name for d in request.app.state.repository.list_databases() if d.kind == "background"]


class NameBody(BaseModel):
    name: str = Field(min_length=1, max_length=200)


class FolderBody(BaseModel):
    #: The id of a model folder of the overview; null when the noted one is gone.
    folder_id: str | None = Field(default=None, max_length=200)


class UploadBody(BaseModel):
    file: str = Field(min_length=1, max_length=400)
    #: The file itself, base64, without a data-URL prefix.
    data_b64: str


class InspectBody(BaseModel):
    upload_id: str
    sheet: str | None = None
    source_id: str | None = None


class ImportBody(BaseModel):
    upload_id: str
    source_id: str | None = None
    label: str | None = Field(default=None, max_length=200)
    mapping: dict[str, Any]


class MoveBody(BaseModel):
    product_ids: list[str] = Field(max_length=20_000)
    node_id: str | None = None


class TreeBody(BaseModel):
    action: Literal["create", "rename", "remove"]
    node_id: str | None = None
    parent_id: str | None = None
    name: str | None = Field(default=None, max_length=200)


class Decision(BaseModel):
    product_id: str
    #: The product data the model was shown (``classify/pending``); without it, the data as they are now.
    revision_id: str | None = None
    family: str | None = Field(default=None, max_length=200)
    duplicate_of: str | None = None
    note: str | None = Field(default=None, max_length=1000)


class ApplyBody(BaseModel):
    decisions: list[Decision] = Field(max_length=1000)


class ConfirmBody(BaseModel):
    #: None confirms every proposal of the portfolio.
    product_ids: list[str] | None = Field(default=None, max_length=20_000)


class DecideBody(BaseModel):
    product_ids: list[str] = Field(min_length=1, max_length=20_000)
    family: str | None = Field(default=None, max_length=200)
    state: Literal["confirmed", "unclassifiable", "pending"]


class ProfileBody(BaseModel):
    body: dict[str, Any]
    #: The person knows that the change makes models built on the earlier profile outdated (409 without).
    confirm: bool = False


class RulesBody(BaseModel):
    skills: list[str] = Field(default_factory=list, max_length=200)
    rules: list[Any] = Field(default_factory=list, max_length=200)
    #: Take the current text of every chosen skill instead of keeping the frozen copies.
    refresh: bool = False
    #: As for the profile: the person knows that the change makes models outdated.
    confirm: bool = False


# -- portfolios ---------------------------------------------------------------------------------------
@router.get("/model-names", summary="The workspace's model names a new model named like this would clash with")
def model_names_like(base: str = Query(min_length=1, max_length=200)) -> dict:
    """Names compare loosely — case, spaces and punctuation aside — as the core resolves them; a worker naming a
    new model asks for the names that fold to the same start instead of reading every model of the workspace."""
    from prism_lca.engine.bootstrap import get_bd

    def fold(text: str) -> str:
        return "".join(ch for ch in text.lower() if ch.isalnum())

    start = fold(base)
    return {"names": [n for n in get_bd().databases if fold(n).startswith(start)]}


@router.get("/portfolios", summary="Portfolios of the workspace, with sources and classification counts")
def list_portfolios() -> dict:
    return portfolios.listing()


@router.post("/portfolios", summary="Create a portfolio")
def create_portfolio(body: NameBody) -> dict:
    return portfolios.create(body.name)


@router.post("/portfolios/{portfolio_id}", summary="Rename a portfolio")
def rename_portfolio(portfolio_id: str, body: NameBody) -> dict:
    return portfolios.rename(portfolio_id, body.name)


@router.post("/portfolios/{portfolio_id}/delete", summary="Delete a portfolio's data (no model is touched)")
def delete_portfolio(portfolio_id: str) -> dict:
    # Checked again where a starting run cannot slip in between: its records would go with the portfolio.
    with reservation.checked_write("changing the orchestration data"):
        return portfolios.delete(portfolio_id)


@router.get("/portfolios/{portfolio_id}/folder", summary="The overview folder a portfolio's models are filed in")
def portfolio_folder(portfolio_id: str) -> dict:
    """The models are those that still exist: a folder keeps its members by name and takes any name, so one
    that is gone would stay in it as an entry for nothing."""
    from prism_lca.engine.bootstrap import get_bd

    out = portfolios.folder(portfolio_id)
    existing = set(get_bd().databases)
    return {**out, "models": [name for name in out["models"] if name in existing]}


@router.post("/portfolios/{portfolio_id}/folder", summary="Note the overview folder a run files the models in")
def note_portfolio_folder(portfolio_id: str, body: FolderBody) -> dict:
    return portfolios.set_folder(portfolio_id, body.folder_id)


# -- import -------------------------------------------------------------------------------------------
@router.post("/portfolios/{portfolio_id}/uploads", summary="Upload a product list (xlsx or csv)")
def upload(portfolio_id: str, body: UploadBody) -> dict:
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
    try:
        content = base64.b64decode(body.data_b64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise PrismError("The uploaded file could not be decoded.", code="invalid_upload",
                         hint="Choose the file again.") from exc
    return importer.save_upload(body.file, content)


@router.post("/portfolios/{portfolio_id}/inspect", summary="Columns of an upload and the proposed mapping")
def inspect(portfolio_id: str, body: InspectBody) -> dict:
    return importer.inspect(portfolio_id, body.upload_id, body.sheet, body.source_id)


@router.post("/portfolios/{portfolio_id}/preview", summary="What importing an upload would change")
def preview(portfolio_id: str, body: ImportBody) -> dict:
    return importer.preview(portfolio_id, body.upload_id, body.source_id, body.mapping)


@router.post("/portfolios/{portfolio_id}/import", summary="Import an upload as a new snapshot of a source")
def import_list(portfolio_id: str, body: ImportBody) -> dict:
    return importer.commit(portfolio_id, body.upload_id, body.source_id, body.label, body.mapping)


# -- products and tree --------------------------------------------------------------------------------
@router.get("/portfolios/{portfolio_id}/products", summary="One page of a portfolio's products")
def list_products(
    portfolio_id: str,
    node: str | None = None,
    q: str | None = Query(default=None, max_length=200),
    classification: Literal["pending", "proposed", "confirmed", "unclassifiable"] | None = None,
    delivery: Literal["present", "missing"] | None = None,
    sort: Literal["name", "key", "family", "classification"] = "name",
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=200, ge=1, le=portfolios.MAX_PAGE),
    ids_only: bool = False,
    family_behind: bool = False,
) -> dict:
    return portfolios.products(portfolio_id, node=node, q=q, classification=classification, delivery=delivery,
                               sort=sort, offset=offset, limit=limit, ids_only=ids_only, behind=family_behind)


@router.get("/portfolios/{portfolio_id}/products/{product_id}", summary="A product with its revisions")
def get_product(portfolio_id: str, product_id: str) -> dict:
    return portfolios.product(portfolio_id, product_id)


@router.post("/portfolios/{portfolio_id}/products/move", summary="Place products in a node by hand")
def move_products(portfolio_id: str, body: MoveBody) -> dict:
    return portfolios.move(portfolio_id, body.product_ids, body.node_id)


@router.get("/portfolios/{portfolio_id}/tree", summary="The portfolio's tree with product counts")
def get_tree(portfolio_id: str) -> dict:
    return portfolios.tree_listing(portfolio_id)


@router.post("/portfolios/{portfolio_id}/tree", summary="Create, rename or remove a tree node")
def edit_tree(portfolio_id: str, body: TreeBody) -> dict:
    return portfolios.tree_edit(portfolio_id, body.action, body.node_id, body.parent_id, body.name)


# -- classification -----------------------------------------------------------------------------------
@router.get("/portfolios/{portfolio_id}/classify/pending", summary="Products waiting for a family")
def classify_pending(portfolio_id: str, limit: int = Query(default=classify.MAX_PENDING, ge=1)) -> dict:
    return classify.pending(portfolio_id, limit)


@router.post("/portfolios/{portfolio_id}/classify/apply", summary="Proposals from the classification run")
def classify_apply(portfolio_id: str, body: ApplyBody) -> dict:
    return classify.apply(portfolio_id, [d.model_dump() for d in body.decisions])


@router.post("/portfolios/{portfolio_id}/classify/confirm", summary="Confirm proposed families")
def classify_confirm(portfolio_id: str, body: ConfirmBody) -> dict:
    return classify.confirm(portfolio_id, body.product_ids)


@router.post("/portfolios/{portfolio_id}/classify/decide", summary="Set products' family by hand")
def classify_decide(portfolio_id: str, body: DecideBody) -> dict:
    return classify.decide(portfolio_id, body.product_ids, body.family, body.state)


@router.get("/portfolios/{portfolio_id}/families", summary="The families of a portfolio")
def get_families(portfolio_id: str) -> dict:
    return classify.family_list(portfolio_id)


# -- profile and rules --------------------------------------------------------------------------------
@router.get("/portfolios/{portfolio_id}/profile", summary="The current processing profile and its history")
def get_profile(portfolio_id: str, request: Request) -> dict:
    return profile.current_profile(portfolio_id, _backgrounds(request))


@router.post("/portfolios/{portfolio_id}/profile", summary="Write a new profile revision")
def write_profile(portfolio_id: str, body: ProfileBody, request: Request) -> dict:
    return profile.write_profile(portfolio_id, body.body, _backgrounds(request), confirm=body.confirm)


@router.get("/portfolios/{portfolio_id}/rules", summary="The current fixed rules and their history")
def get_rules(portfolio_id: str) -> dict:
    return profile.current_rules(portfolio_id)


@router.post("/portfolios/{portfolio_id}/rules", summary="Write a new rule revision (skills frozen now)")
def write_rules(portfolio_id: str, body: RulesBody) -> dict:
    return profile.write_rules(portfolio_id, body.skills, body.rules, refresh=body.refresh, confirm=body.confirm)


# -- the whole data -----------------------------------------------------------------------------------
@router.get("/data", summary="Whether this workspace has orchestration data")
def data_state() -> dict:
    return {"exists": store.data_dir().exists()}


@router.post("/data/remove", summary="Remove prism_meta/orchestration/ of the active workspace, nothing else")
def remove_data() -> dict:
    with reservation.checked_write("changing the orchestration data"):
        return store.remove_data()


@router.get("/storage", summary="What the orchestration data takes on disk, and what freeing would release")
def storage_summary() -> dict:
    return storage.summary()


@router.post("/storage/free", summary="Delete expired backup files, older originals and abandoned uploads")
def storage_free() -> dict:
    return storage.free()
