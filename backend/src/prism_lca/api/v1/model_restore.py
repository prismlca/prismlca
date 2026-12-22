"""Restore points, restoring a model in place and emptying it — see `engine/restore_point.py` and `engine/model_restore.py`."""
from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from prism_lca.api.v1.deps import require_token
from prism_lca.engine import commands, lca, model_restore, restore_point

router = APIRouter(prefix="/model", tags=["model"], dependencies=[Depends(require_token)])


class RestorePointRequest(BaseModel):
    database: str


@router.post("/restore-point", summary="Everything a model holds, as a restore point (reads only)")
def restore_point_of(body: RestorePointRequest) -> dict:
    """Under the calculation lock and then the project's, like the fingerprint: one consistent state, never a
    scenario's temporary parameter values. Reading is free while a batch run holds the workspace."""
    with lca._LCA_LOCK, commands.PROJECT_LOCK:
        commands.assert_expected_project()
        return restore_point.capture(body.database)


class RestoreRequest(BaseModel):
    database: str
    point: dict[str, Any]
    #: The model's content digest the caller saw; the restore is refused when it is no longer that.
    expect_content: str | None = None
    #: Restore whatever the model holds now — only to finish a restore that was interrupted.
    force: bool = False
    source: str = "user"


# A plain `def` in the shared pool, like a rename: it takes the calculation lock first (a scenario's parameter
# window holds it from apply to restore), and waiting for it in the edit lane would hold up every short edit.
@router.post("/restore", summary="Put a model back to a restore point, in place")
def restore(request: Request, body: RestoreRequest) -> dict:
    with lca._LCA_LOCK, commands.project_guard():
        commands.assert_expected_project()
        result = model_restore.restore(body.database, body.point, expect_content=body.expect_content,
                                       force=body.force)
    if result["changed"]:
        request.app.state.search.invalidate(body.database)  # the search index is keyed by name, see rename
        # A lifecycle line like a rename or a deletion: the undo steps describe a state that is gone.
        request.app.state.command_bus.note(
            body.source, "restore_model", f"Restore model '{body.database}' from a backup", database=body.database
        )
        request.app.state.command_bus.forget_model(body.database)
    return result


class EmptyRequest(BaseModel):
    database: str
    source: str = "user"
    # The model hash it is expected to have (engine/model_fingerprint.py `compute`): emptied only while unchanged.
    expect_model: str | None = None


# Like a restore: a lifecycle operation under the calculation lock, not an undo step.
@router.post("/empty", summary="Empty a model in place: no processes, parameters or content left")
def empty(request: Request, body: EmptyRequest) -> dict:
    with lca._LCA_LOCK, commands.project_guard():
        commands.assert_expected_project()
        result = model_restore.empty(body.database, body.expect_model)
    if result["changed"]:
        request.app.state.search.invalidate(body.database)
        request.app.state.command_bus.note(body.source, "empty_model", f"Empty model '{body.database}'",
                                           database=body.database)
        request.app.state.command_bus.forget_model(body.database)
    return result
