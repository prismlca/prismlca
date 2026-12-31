"""Database endpoints (of the active project)."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request
from pydantic import Base64Bytes, BaseModel, Field

from prism_lca.api import edit_lane
from prism_lca.api.v1.deps import require_token
from prism_lca.engine import (
    commands,
    copy_map,
    lca,
    model_cascade,
    model_folders,
    model_from_archive,
    model_names,
    model_scope,
    param_window,
)
from prism_lca.repository.base import DatabaseInfo, RenamedDatabase

router = APIRouter(prefix="/databases", tags=["databases"], dependencies=[Depends(require_token)])


class CreateForegroundRequest(BaseModel):
    name: str = "foreground"
    #: An id the creator finds the model by later, whatever it is called by then (a batch run's
    #: provisioning step: after an interruption it tells its own model from a namesake).
    birth: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{1,64}$")


class DuplicateForegroundRequest(BaseModel):
    source: str
    name: str
    #: As for a new model (CreateForegroundRequest): the copy is found by it later, and a copy whose
    #: copying was cut off is told apart as half made (``pending`` at ``/born``).
    birth: str | None = Field(None, pattern=r"^[A-Za-z0-9_-]{1,64}$")


class FromArchiveRequest(BaseModel):
    #: A stored model, packed (engine/model_archive.py).
    archive: Base64Bytes
    name: str
    #: Asked again with the same id, the copy that is there already is the answer.
    birth: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")


class RenameForegroundRequest(BaseModel):
    database: str
    name: str
    source: str = "user"


class DeleteForegroundRequest(BaseModel):
    database: str
    source: str = "user"


class FolderRequest(BaseModel):
    name: str
    #: The folder to create it in; null / "" creates it at the top.
    parent: str | None = None


class FolderRenameRequest(BaseModel):
    id: str
    name: str


class FolderMoveRequest(BaseModel):
    id: str
    #: null / "" moves the folder to the top.
    parent: str | None = None


class FolderDeleteRequest(BaseModel):
    id: str


class FolderAssignRequest(BaseModel):
    database: str
    #: null / "" takes the model out of whatever folder it is in.
    folder_id: str | None = None


@router.get("/folders", summary="Model folders and which model sits in which")
async def list_folders() -> dict:
    """Both halves in one call — see `model_folders.state` for why they cannot be fetched apart."""
    return model_folders.state()


# The folder writes are plain `def`: they take the folder store's lock, which waits while the workspace is
# switched (engine/workspace_gate.py) — in the thread pool, not on the event loop.
@router.post("/folders", summary="Create a model folder")
def create_folder(body: FolderRequest) -> dict:
    return model_folders.create(body.name, body.parent or None)


@router.post("/folders/rename", summary="Rename a model folder")
def rename_folder(body: FolderRenameRequest) -> dict:
    return model_folders.rename(body.id, body.name)


@router.post("/folders/move", summary="Move a folder, with everything in it, into another or to the top")
def move_folder(body: FolderMoveRequest) -> dict:
    return model_folders.move(body.id, body.parent or None)


@router.post("/folders/delete", summary="Delete a folder (what is in it survives, one level up)")
def delete_folder(body: FolderDeleteRequest) -> dict:
    return model_folders.delete(body.id)


@router.post("/folders/assign", summary="Move a model into a folder, or out of one")
def assign_folder(body: FolderAssignRequest) -> dict:
    return model_folders.assign(body.database, body.folder_id or None)


@router.get("/born/{birth}", summary="The model created with this birth id, if it still exists")
def born(request: Request, birth: str) -> dict:
    repo = request.app.state.repository
    name = repo.database_born(birth)
    # A copy whose copying never finished is half made: its creator deletes it and copies again.
    return {"database": name, "pending": bool(name and repo.database_pending(name))}


@router.get("/copy-map", summary="Which codes of a copied model are which codes of its original")
def get_copy_map(database: str = Query(..., max_length=200)) -> dict:
    return copy_map.copy_map(database)


@router.get("", response_model=list[DatabaseInfo], summary="List databases with read-only status")
async def list_databases(request: Request) -> list[DatabaseInfo]:
    return request.app.state.repository.list_databases()


@router.post(
    "/foreground",
    response_model=DatabaseInfo,
    summary="Create a writable foreground database",
)
@edit_lane.route
def create_foreground(request: Request, body: CreateForegroundRequest) -> DatabaseInfo:
    model_scope.assert_no_new_model("create a model")
    model_names.assert_allowed(body.name)
    # Check and mutation as one step: a project switch cannot land in between.
    with commands.project_guard():
        info = request.app.state.repository.create_foreground_database(body.name, birth=body.birth)
    request.app.state.command_bus.note(
        "user", "create_model", f"Create model '{body.name}'", database=body.name
    )
    return info


@router.post(
    "/foreground/duplicate",
    response_model=DatabaseInfo,
    summary="Duplicate a foreground model into a new writable database",
)
def duplicate_foreground(request: Request, body: DuplicateForegroundRequest) -> DatabaseInfo:
    # In the shared pool: it waits for a calculation that has the source in a scenario, and the edits do not wait
    # with it.
    model_scope.assert_no_new_model("copy a model")
    model_names.assert_allowed(body.name)
    with edit_lane.in_starting_workspace(), param_window.at_baseline(body.source), commands.project_guard():
        commands.assert_expected_project()
        info = request.app.state.repository.duplicate_foreground_database(body.source, body.name, birth=body.birth)
    # The new model starts with one line and looks like it came from nothing, while all of its
    # substance came from `source`. `related` is what lets its history say so.
    # A copy lands beside its original, which is where the person who made it will look for it.
    model_folders.copy(body.source, body.name)
    request.app.state.command_bus.note(
        "user", "duplicate_model", f"Duplicate model '{body.source}' → '{body.name}'",
        database=body.name, related=body.source,
    )
    return info


# A plain `def` in the shared pool, like a restore: it takes the calculation lock first.
@router.post("/foreground/from-archive", summary="Open a stored model as a new writable database")
def create_from_archive(request: Request, body: FromArchiveRequest) -> dict:
    model_scope.assert_no_new_model("copy a model")
    model_names.assert_allowed(body.name)
    with lca._LCA_LOCK, commands.project_guard():
        commands.assert_expected_project()
        made = model_from_archive.create(body.archive, body.name, body.birth)
    if made["created"]:
        name, source = made["database"], made["source"]
        request.app.state.search.invalidate(name)  # the index is keyed by name, see rename
        request.app.state.command_bus.note(
            "user", "open_archived_model", f"Open an earlier state of '{source}' as the new model '{name}'",
            database=name, related=source,
        )
    return made


# `def`, not `async def`: a rename rewrites rows in both SQLite files and moves every per-model store,
# and on the event loop that held up every other request — a health poll, a calculation abort — for its
# whole duration. In the threadpool it can wait for the calculation lock without stalling anyone else.
@router.post(
    "/foreground/rename",
    response_model=RenamedDatabase,
    response_model_exclude_none=True,  # `warning` only when something did not follow
    summary="Rename a foreground model",
)
def rename_foreground(request: Request, body: RenameForegroundRequest) -> RenamedDatabase:
    # The chat may rename its own model; the cascade that follows (other models' comparison lists and
    # views point at the new name) keeps the workspace consistent and writes no content.
    model_scope.assert_model_write(body.database)
    # Only a new name is checked, so an existing name keeps working.
    if body.name.strip() != body.database:
        model_cascade.assert_new_name(body.database, body.name)
    # Under the lock a scenario window holds while it writes its overrides into the model's parameters and
    # restores them: a rename in between carried the overrides off under the new name, and the restore,
    # looking under the old one, found nothing to put back. The order is the parameter routes': the
    # calculation lock, then the project's.
    with lca._LCA_LOCK, commands.project_guard():
        info = request.app.state.repository.rename_foreground_database(body.database, body.name)
    # The search index is keyed by database name — drop the old one or a future database reusing
    # the old name would serve stale results.
    request.app.state.search.invalidate(body.database)
    # The NEW name: append-only means the log is never rewritten, so a rename is a line in the
    # history of the model as it is called from now on, and reading back further is the reader's job.
    # `related` stays empty — it means "came from another model", not "used to be called".
    #
    # `previous_name` is what makes reading back possible, and it has to be a **field**: this note and
    # its siblings (`create_model`, `delete_model`) are the timeline the read side walks, and an entry
    # belongs to whichever model carried its name *at its position in the log*. The sentence
    # below stays exactly as it is — it is what the user reads — but it is not what the resolver
    # reads: a model name is free text and may itself contain quotes or an arrow, so parsing
    # "Rename model 'A' → 'B'" would be guessing identity out of prose, which is F3's family.
    # Folder membership travels with the rename inside the repository's cascade (per_model_stores),
    # like every other name-keyed store — it used to be this route's job, so a rename that did not
    # come through here quietly emptied the folder the model was filed in.
    request.app.state.command_bus.note(
        body.source, "rename_model", f"Rename model '{body.database}' → '{body.name}'",
        database=body.name, previous_name=body.database,
    )
    # Its undo steps name the old model and cannot follow it.
    request.app.state.command_bus.forget_model(body.database)
    return info


@router.post("/foreground/delete", summary="Delete a foreground model and its processes")
@edit_lane.route
def delete_foreground(request: Request, body: DeleteForegroundRequest) -> dict:
    model_scope.assert_no_new_model("delete a model")
    with commands.project_guard():
        result = request.app.state.repository.delete_foreground_database(body.database)
    request.app.state.search.invalidate(body.database)  # see rename: index is name-keyed
    # The entries keep pointing at a name that no longer exists, and that is right — the history
    # says the model was there; the audit view marks such entries ("model no longer exists").
    # Folder membership is cleared by the repository's cascade (per_model_stores) — otherwise a
    # future model created under the same name would inherit a folder nobody chose.
    request.app.state.command_bus.note(
        body.source, "delete_model", f"Delete model '{body.database}'", database=body.database
    )
    # A model created later under this name must not inherit its undo steps.
    request.app.state.command_bus.forget_model(body.database)
    return result
