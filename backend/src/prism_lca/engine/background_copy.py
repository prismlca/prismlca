"""Background data for a new workspace, taken over from another workspace of this installation.

Importing a release again gives the same data at the price of the import and, above all, of the search index,
which the local model computes for up to two hours. Another workspace has both already.

What is copied: the chosen background databases with their search indexes, the elementary flows with theirs,
the impact methods, and what belongs to them (the calculation arrays, the location codes and names). What is
not: models, My processes, the user's own impact methods, and everything under ``prism_meta`` but the
geography names, which come from the ecoinvent release.

**A true copy.** Rows keep their ids, because the calculation arrays and the impact methods refer to them, and
the registry entries stay as they are, because models are compared by the identity of their background
(``engine/model_fingerprint.py``). Every byte is written anew: no links and no shared blocks, so nothing that
happens to one workspace reaches the other. The elementary flows come whole, including those only a database
left behind had added: the index and the methods were made for that list.

**Rows, not the file.** Brightway keeps all databases of a workspace in one SQLite file. Copying that file and
deleting the models from the copy takes twice as long as copying the wanted rows (the file has to be compacted
afterwards, or the deleted models stay in it), and a crash half-way leaves somebody's models where they do not
belong.

**All or nothing.** The copy goes into the active workspace, which must hold no database. The rows are one
transaction and the registries are written last, the one of the databases at the very end, so until then the
workspace counts as empty: after an error, a cancel or a crash it can be filled again, by a copy or by an
import (which drops methods without a database, ``ecoinvent._drop_orphaned_methods``). It runs as the background import
job does (``engine/ecoinvent.py``: one at a time, no workspace switch, deletion or backup meanwhile), so
nobody works in the source: it is not the active workspace, and cannot become it.
"""
from __future__ import annotations

import json
import pickle
import shutil
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import closing, contextmanager
from pathlib import Path

from prism_lca import _log
from prism_lca.engine import geography_names, left_workspace, registry_writes
from prism_lca.engine.backgrounds import common as backgrounds
from prism_lca.engine.backup_archive import RESERVE
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.ecoinvent import (
    _CANCEL,
    BIOSPHERE_DB,
    ImportStatus,
    JobState,
    _assert_idle,
    _before_a_failed_end,
    _begin_writing,
    _claims_workspace,
    _enter,
    _failed,
    _update,
    status,
)
from prism_lca.engine.ecoinvent_inventory import ImportCancelled
from prism_lca.errors import PrismError
from prism_lca.search.index import VectorIndex
from prism_lca.search.index_location import index_base

#: Rows per step: between two steps the job reports its progress and looks for a cancel and for free space.
_CHUNK = 20_000
#: What building the SQLite indexes adds to the file, as a share of its size before (measured: a quarter).
_INDEX_SHARE = 0.4
#: Brightway's own (bw2data ``SQLiteBackend._add_indices``). It creates them with the first large write only, so
#: a new workspace has none, and without them every lookup would read the whole table.
_INDEXES = {
    "activitydataset_key": 'CREATE UNIQUE INDEX "activitydataset_key" ON "activitydataset" ("database", "code")',
    "exchangedataset_input": 'CREATE INDEX "exchangedataset_input" ON "exchangedataset" '
    '("input_database", "input_code")',
    "exchangedataset_output": 'CREATE INDEX "exchangedataset_output" ON "exchangedataset" '
    '("output_database", "output_code")',
}
#: Where the copying of the rows ends on the progress bar; the SQLite indexes and the files follow.
_ROWS_DONE = 0.75


# -- the workspaces to copy from ---------------------------------------------------------------------------
def _folder(name: str) -> Path | None:
    """The folder of a workspace, whichever is active; None when there is none by that name."""
    from bw2data.project import ProjectDataset

    row = ProjectDataset.get_or_none(ProjectDataset.name == name)
    return Path(get_bd().projects._project_dir(row)) if row is not None else None


def _databases_of(folder: Path) -> dict[str, dict]:
    """The database registry of a workspace, read from its file: opening the workspace would switch to it."""
    file = folder / "databases.json"
    return json.loads(file.read_text(encoding="utf-8")) if file.is_file() else {}


def _rows_file(folder: Path) -> Path:
    return folder / "lci" / "databases.db"


@contextmanager
def _reading(file: Path) -> Iterator[sqlite3.Connection]:
    """A read-only connection. A file that a crash left with an unfinished write is refused by SQLite: opening
    the workspace once puts it right."""
    with closing(sqlite3.connect(f"{file.as_uri()}?mode=ro", uri=True)) as con:
        yield con


def _offered(folder: Path) -> list[dict]:
    """The background databases of a workspace that can be copied: complete ones that draw on nothing but
    themselves and the elementary flows."""
    registry = _databases_of(folder)
    if BIOSPHERE_DB not in registry or not _rows_file(folder).is_file():
        return []
    found = []
    with _reading(_rows_file(folder)) as con:
        for name, meta in sorted(registry.items()):
            if not backgrounds.is_background_entry(name, meta):
                continue
            if set(meta.get("depends") or ()) - {name, BIOSPHERE_DB}:
                continue
            count = con.execute("SELECT count(*) FROM activitydataset WHERE database = ?", (name,)).fetchone()[0]
            if not count:
                continue  # an interrupted import
            raw = meta.get(backgrounds.REGISTRY_KEY)
            info = backgrounds.recorded_info(raw) if raw else backgrounds.infer_from_name(name)
            found.append(
                {
                    "name": name,
                    "label": (info.label if info else "") or name,
                    "activities": count,
                    "indexed": VectorIndex.exists(index_base(folder / "prism_search", name)),
                }
            )
    return found


def _most_bytes(folder: Path) -> int:
    """What a copy takes on disk at most: every file it draws on, whole, whatever is chosen."""
    parts = [folder / name for name in ("processed", "intermediate", "prism_search")]
    files = [f for part in parts for f in part.rglob("*") if f.is_file()]
    return sum(f.stat().st_size for f in [_rows_file(folder), *files])


def sources() -> list[dict]:
    """Every workspace with background data to copy, the largest choice first. The active one as well: a new
    workspace is usually made while standing in the one that has the data."""
    found = []
    for name in sorted(p.name for p in get_bd().projects):
        try:
            folder = _folder(name)
            databases = _offered(folder) if folder is not None else []
            if databases:
                found.append({"workspace": name, "databases": databases, "max_bytes": _most_bytes(folder)})
        except (OSError, ValueError, sqlite3.Error) as exc:  # one unreadable workspace must not hide the others
            _log.swallowed(exc, "background_copy.sources")
    return sorted(found, key=lambda s: -len(s["databases"]))


# -- the job -----------------------------------------------------------------------------------------------
@_claims_workspace
def start_copy(
    source: str,
    databases: list[str],
    *,
    run_in_thread: bool = True,
    on_done: Callable[[list[str]], None] | None = None,
) -> ImportStatus:
    """Copy ``databases`` of the workspace ``source`` into the active one, which must be empty. ``on_done``
    runs with the names of everything copied once the data is in place."""
    _assert_idle()
    bd = get_bd()
    project = bd.projects.current
    if len(bd.databases):
        raise PrismError(
            f"Workspace '{project}' already holds data; background data is copied into an empty workspace only.",
            code="workspace_not_empty",
            status_code=409,
            hint="Create a new workspace and choose the workspace to copy from there.",
        )
    folder = _folder(source) if source != project else None
    try:
        offered = {d["name"]: d for d in _offered(folder)} if folder is not None else {}
    except (OSError, ValueError, sqlite3.Error) as exc:
        raise _unreadable(source, exc) from exc
    wanted = list(dict.fromkeys(databases))
    missing = [name for name in wanted if name not in offered]
    if missing or not wanted:
        raise PrismError(
            f"Workspace '{source}' has no background database '{missing[0]}' to copy."
            if missing
            else "No background database was chosen.",
            code="background_not_found",
            status_code=404 if missing else 400,
            hint="Choose at least one of the background databases a workspace offers.",
        )
    _CANCEL.clear()
    _update(
        state=JobState.running,
        step="starting",
        detail="",
        project=project,
        database=wanted[0],
        progress=0.0,
        cancellable=True,
        started_at=time.time(),
        copied_from=source,
    )
    args = (folder, source, project, wanted, [offered[name]["label"] for name in wanted], on_done)
    if run_in_thread:
        threading.Thread(target=left_workspace.reader(_run_copy), args=args, daemon=True).start()
    else:
        _run_copy(*args)
    return status()


def _unreadable(source: str, exc: Exception) -> PrismError:
    return PrismError(
        f"The data of workspace '{source}' could not be read ({exc}).",
        code="workspace_unreadable",
        status_code=409,
        hint="Open that workspace once, then try again.",
    )


def _run_copy(
    folder: Path,
    source: str,
    project: str,
    databases: list[str],
    labels: list[str],
    on_done: Callable[[list[str]], None] | None,
) -> None:
    from prism_lca.engine.lca import _LCA_LOCK, invalidate_lca_cache

    names = [BIOSPHERE_DB, *databases]
    try:
        _enter(project)
        # Both locks for the whole copy: the rows are one transaction, and anything else that wrote into this
        # workspace meanwhile would run into SQLite's lock. There is nothing in it yet to work on.
        with _LCA_LOCK, registry_writes.held():
            if len(get_bd().databases):  # something was created between the request and this moment
                raise PrismError(f"Workspace '{project}' is no longer empty.", code="workspace_not_empty")
            target = Path(get_bd().projects.dir)
            methods = _methods_of(folder)
            with _rows_copied(_rows_file(folder), _rows_file(target), names):
                _copy_files(folder, target, names, methods)
            _register(folder, names, methods)
        invalidate_lca_cache()
        if on_done is not None:
            # Before the end is reported: that lets a workspace switch through, and what follows (the search
            # indexes) is lined up for the active workspace.
            on_done(names)
        _update(
            state=JobState.done,
            step="finished",
            detail=f"Copied {' and '.join(labels)} from workspace “{source}”, with {len(methods)} impact methods.",
            progress=1.0,
        )
    except ImportCancelled:
        _before_a_failed_end(project)
        _update(
            state=JobState.cancelled,
            step="cancelled",
            detail="Copy cancelled; the workspace is still empty.",
            progress=None,
            cancellable=False,
        )
    except Exception as exc:  # noqa: BLE001 - surface any engine error to the client
        _log.swallowed(exc, "background_copy")
        _before_a_failed_end(project)
        _failed(exc)


def _assert_room(target: Path, needed: int = 0) -> None:
    free = shutil.disk_usage(target).free
    if free - needed < RESERVE:
        raise PrismError(
            f"There is not enough free disk space for the copy: {free / 1e9:.1f} GB are left.",
            code="copy_no_room",
            status_code=507,
            hint="Nothing was copied. Free some space and try again.",
        )


@contextmanager
def _rows_copied(source: Path, target: Path, names: list[str]) -> Iterator[None]:
    """The nodes and exchanges of ``names``, in one transaction on the workspace's own SQLite file. It is
    committed when the block ends and undone when the block fails."""
    marks = ",".join("?" * len(names))
    # The plus keeps SQLite off the column's index: reading the file front to back is several times faster
    # than looking up nearly every row of it.
    picks = {
        "activitydataset": f"FROM activitydataset WHERE +database IN ({marks})",
        "exchangedataset": f"FROM exchangedataset WHERE +output_database IN ({marks})",
    }
    with _reading(source) as src, closing(sqlite3.connect(target, timeout=60, isolation_level=None)) as dst:
        _update(step="copying", detail="Reading what there is to copy…")
        total = sum(
            src.execute(f"SELECT count(*) {pick.replace('+', '')}", names).fetchone()[0] for pick in picks.values()
        )
        dst.execute("BEGIN IMMEDIATE")
        try:
            for name in _INDEXES:  # built once at the end instead of row by row
                dst.execute(f'DROP INDEX IF EXISTS "{name}"')
            done = 0
            for table, pick in picks.items():
                # Rows without a registry entry belong to nothing; here they would clash with the copied ids.
                dst.execute(f"DELETE FROM {table}")
                columns = [row[1] for row in dst.execute(f"PRAGMA table_info({table})")]
                listed = ", ".join(f'"{c}"' for c in columns)
                insert = f"INSERT INTO {table} ({listed}) VALUES ({','.join('?' * len(columns))})"
                rows = src.execute(f"SELECT {listed} {pick}", names)
                while chunk := rows.fetchmany(_CHUNK):
                    if _CANCEL.is_set():
                        raise ImportCancelled
                    _assert_room(target.parent)
                    dst.executemany(insert, chunk)
                    done += len(chunk)
                    _update(
                        detail=f"{done:,} of {total:,} datasets and exchanges",
                        progress=_ROWS_DONE * done / max(total, 1),
                    )
            _assert_room(target.parent, int(target.stat().st_size * _INDEX_SHARE))
            _begin_writing(step="finishing", detail="Preparing the copied data…", progress=_ROWS_DONE)
            for i, sql in enumerate(_INDEXES.values(), 1):
                dst.execute(sql)
                _update(progress=_ROWS_DONE + 0.2 * i / len(_INDEXES))
            yield
            dst.execute("COMMIT")
        except BaseException:
            if dst.in_transaction:
                dst.execute("ROLLBACK")
            raise


def _methods_of(folder: Path) -> dict[tuple, dict]:
    """The impact methods that came with the background data; the user's own ones carry ``prism_custom``. One
    whose files are not there (its write was interrupted) cannot be calculated with, and is left behind."""
    found = {}
    for name, meta in json.loads((folder / "methods.json").read_text(encoding="utf-8")):
        if meta.get("prism_custom"):
            continue
        if all((folder / file).is_file() for file in _method_files(meta)):
            found[tuple(name)] = meta
        else:
            _log.swallowed(FileNotFoundError(f"impact method {name} has no factors"), "background_copy")
    return found


def _method_files(meta: dict) -> list[Path]:
    from bw_processing import clean_datapackage_name  # how bw2data names a processed file

    return [
        Path("processed") / clean_datapackage_name(f"{meta['abbreviation']}.zip"),
        Path("intermediate") / f"{meta['abbreviation']}.pickle",
    ]


def _arrays_file(name: str) -> Path:
    return Path("processed") / get_bd().Database(name).filename_processed()


def _copy_files(source: Path, target: Path, names: list[str], methods: dict[tuple, dict]) -> None:
    """The calculation arrays, the impact methods' factors, the search indexes and the geography names."""
    files = [_arrays_file(name) for name in names]
    for meta in methods.values():
        files += _method_files(meta)
    for name in names:
        base = index_base(source / "prism_search", name)
        files += [f.relative_to(source) for f in (VectorIndex._npz(base), VectorIndex._json(base))]
    files.append(geography_names._path().relative_to(target))
    present = [f for f in files if (source / f).is_file()]
    _assert_room(target, sum((source / f).stat().st_size for f in present))
    _update(detail="Copying impact methods and search index…", progress=0.95)
    for file in set(files) - set(present):  # left by an earlier attempt from another workspace
        (target / file).unlink(missing_ok=True)
    for file in present:
        (target / file).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source / file, target / file)


def _register(source: Path, names: list[str], methods: dict[tuple, dict]) -> None:
    """Enter what was copied in the workspace's registries, the databases last: with them it counts as filled."""
    bd = get_bd()
    registry = _databases_of(source)
    with (source / bd.geomapping.filename).open("rb") as handle:
        bd.geomapping.data = pickle.load(handle)  # the numbers the calculation arrays use for locations
    bd.geomapping.flush(signal=False)
    bd.methods.data = methods
    bd.methods.flush(signal=False)
    entries = {name: registry[name] for name in names}
    for name, meta in entries.items():
        if not (source / _arrays_file(name)).is_file():
            meta["dirty"] = True  # Brightway makes the arrays from the rows before the next calculation
    bd.databases.data = entries
    bd.databases.flush(signal=False)
