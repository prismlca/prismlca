"""A backup of the whole project — for yourself, and not to be sent to anybody.

The third of the three things people mean by "export", and the one most easily confused with the
other two. A `.prism` bundle is a **model** and refers to its background data. The Excel sheets are an
**interchange** for Brightway. This is a **backup**: the entire project directory, which includes your
ecoinvent copy, and is therefore gigabytes and must not leave your machine.

Because that distinction is the whole point, this module states it in three places — here, in the
response, and in the UI — rather than trusting a dialog to keep saying it.

`bw2io.backup_project_directory()` does the tar; what it does not know about is `prism_meta/`, which
holds the tags, scenarios, study metadata, reports, views and the audit log. Those live *inside* the
project directory, so the tar takes them along — verified by a test, because if that ever changed the
backup would silently be missing everything PrismLCA knows and nothing would say so.
"""
from __future__ import annotations

from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, ExitStack, contextmanager
from pathlib import Path

from prism_lca.engine.bootstrap import get_bd
from prism_lca.errors import PrismError

#: Said in the response, not only in a dialog: a redesign of the UI cannot lose this.
WARNING = (
    "This archive contains the whole workspace — including your copy of the background database "
    "(ecoinvent). It is licensed data: keep the file for yourself, and do not pass it on. To share a "
    "model, export it as a .prism bundle instead, which refers to the background database rather than "
    "containing it."
)


#: Stores in the workspace whose writers take neither of the two locks an archive is taken under (an SQLite
#: file of their own) hand in a context manager that holds those writers back. An archive is taken inside all
#: of them, so it never catches such a file halfway through a write.
_HOLDS: list[Callable[[], AbstractContextManager]] = []


def hold_while_archiving(hold: Callable[[], AbstractContextManager]) -> None:
    if hold not in _HOLDS:
        _HOLDS.append(hold)


@contextmanager
def writers_held() -> Iterator[None]:
    """Every registered store quiet until the block ends (see ``_HOLDS``)."""
    with ExitStack() as stack:
        for hold in list(_HOLDS):
            stack.enter_context(hold())
        yield


@contextmanager
def workspace_quiet() -> Iterator[str]:
    """Nothing writes into the active workspace's folder until the block ends: the moment an archive is taken.
    Yields the active workspace, read under the locks: every switch holds them, so the workspace archived, the
    one whose stores are held and the one bw2io writes its metadata into are the same.

    bw2data writes its SQLite files in place (``lci/databases.db``, ``parameters.db``; rollback journal). A
    commit while tar copies one leaves pages from before and after it in the archive, a copy that restores to
    a corrupt workspace, and nobody notices until the restore. So every writer is held back:

    - ``lca._LCA_LOCK``: calculations, parameter and scenario changes, the library import. A scenario window
      would otherwise be archived with its overrides.
    - ``commands.PROJECT_LOCK``: every edit, from the window, the chat or an MCP client.
    - ``_HOLDS``: the stores with a lock of their own.
    - A background import holds neither lock while it writes, for minutes. A running one is refused, under the
      project lock, which the start of an import takes as well.

    Lock order as everywhere: the LCA lock, then the project lock. The archive takes minutes with a large
    workspace. Edits wait that long in the edit lane, off the event loop (``api/edit_lane.py``), and land
    afterwards in their order. Searches wait in the thread pool, because every search reads the workspace
    under the project lock. Calculations waited for the archive before.
    """
    from prism_lca.engine import ecoinvent, lca
    from prism_lca.engine.commands import PROJECT_LOCK

    with lca._LCA_LOCK, PROJECT_LOCK, writers_held():
        project = get_bd().projects.current
        if not project:
            raise PrismError("No workspace is active.", code="no_project")
        ecoinvent.assert_no_import_running("a backup", would="archive it half-written")
        yield project


def estimate() -> dict:
    """How big the archive will be, roughly, so nobody starts a multi-gigabyte write by accident."""
    bd = get_bd()
    base = Path(bd.projects.dir)
    total = 0
    for path in base.rglob("*"):
        if path.is_file():
            try:
                total += path.stat().st_size
            except OSError:  # a file that vanished between listing and stat is not worth failing over
                continue
    return {
        "project": bd.projects.current,
        "bytes": total,
        "databases": sorted(bd.databases),
        "warning": WARNING,
    }


def write(target_dir: str | None = None) -> dict:
    """Write the archive and return where it went. Deliberately not streamed through the API.

    A project backup is measured in gigabytes; pushing that through the IPC bridge as base64 would
    triple it in memory for no gain. It lands as a file and the response says where — the one export in
    the app that hands over a path instead of bytes, for a reason that is about size, not taste.
    """
    from bw2io import backup_project_directory

    dest = Path(target_dir).expanduser() if target_dir else Path.home()
    if not dest.is_dir():
        raise PrismError(f"'{dest}' is not a directory.", code="backup_target_missing",
                         hint="Choose an existing folder to write the archive into.")
    with workspace_quiet() as project:
        out = backup_project_directory(project, dir_backup=str(dest))
    path = Path(str(out))
    return {
        "project": project,
        "path": str(path),
        "bytes": path.stat().st_size if path.exists() else 0,
        "warning": WARNING,
    }
