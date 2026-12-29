"""Folders for the model list — organisational only, project-scoped.

A folder is a named bucket a model can sit in. It has no effect on anything a model *is*: no
calculation, no export, no identity. Its whole job is that a project with forty models is a list
nobody can read, and grouping them by what they are for is how a person finds one again.

A folder may sit inside another, :data:`MAX_DEPTH` levels at most, the top one counted. The list is a
narrow panel, and every level costs it width and the reader a click; four is what a category, its
families and a folder of somebody's own around them need. A model belongs to at most one folder, whether
or not that folder has folders of its own; the ones in none are shown together at the end, which is the
state every model starts in and most stay in.

Ordered by NAME, always, and not by anything the user can drag. A hand-made order is a thing to
maintain, and it stops being right the moment somebody adds a folder while looking somewhere else;
alphabetical is the order you can predict without having seen the list before.

Stored beside the parameter groups (``prism_meta/model_folders.json``) and in the same shape of
file: a list of ``{id, name, parent}`` plus a ``{database: folder_id}`` map. ``parent`` is the id of the
folder around it and is left out at the top, so a file from before there were subfolders reads as it always
did. A version from then can also write the file: it keeps ``parent`` on the folders it leaves alone, but it
deletes a folder without looking whether others name it. So what is read is put right first (:func:`_load`):
a folder whose parent is gone, or that sits in a circle, is at the top, and a model filed in a folder that
does not exist is in none. Nothing may disappear from the list because of what the file says.

Membership is keyed by model NAME rather than by anything inside the model, so it has to follow a rename —
see :func:`rename_database`, which the rename route calls for exactly that reason.
"""
from __future__ import annotations

import unicodedata
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from prism_lca.engine._store import prism_meta_dir, read_json, write_json_atomic
from prism_lca.engine.model import new_uid
from prism_lca.engine.workspace_gate import StoreLock
from prism_lca.errors import PrismError

#: Read-modify-write on one shared file — module functions, so the lock is module-level. A store lock: no
#: workspace switch falls inside one (engine/workspace_gate.py).
_LOCK = StoreLock("model_folders")

#: Levels of folders, the top one counted. The interface learns it from :func:`state`; it is written nowhere else.
MAX_DEPTH = 4


def _sort_key(name: str) -> str:
    """How a person expects a list of names to read, not how their codepoints happen to fall.

    ``casefold()`` alone is not enough: it turns "Ö" into "ö", which sorts after "z" and drops
    "Ölheizung" off the end of the list, past "Zink". Decomposing first and dropping the combining
    marks puts it where a reader looks for it — between "Obst" and "Papier".
    """
    folded = unicodedata.normalize("NFKD", name or "").casefold()
    return "".join(c for c in folded if not unicodedata.combining(c))


def _path() -> Path:
    return prism_meta_dir() / "model_folders.json"


def _load() -> dict:
    """The file's content, put right where it names a folder that is not there (see the module's head).

    Reading writes nothing; the next change writes the state it started from, which is the one people saw."""
    raw = read_json(_path(), default=None)
    if not isinstance(raw, dict):
        return {"folders": [], "of": {}}
    folders = [dict(f) for f in raw.get("folders") or []]
    named = {f["id"]: f.get("parent") for f in folders}
    for f in folders:
        parent = f.pop("parent", None)
        if isinstance(parent, str) and parent in named and not _in_a_circle(f["id"], named):
            f["parent"] = parent
    return {"folders": folders, "of": {db: fid for db, fid in (raw.get("of") or {}).items() if fid in named}}


def _in_a_circle(fid: str, parents: dict) -> bool:
    """Whether following the parents from ``fid`` comes back to it. A folder that only hangs below a circle is
    not in one: it keeps its place under a folder that is at the top."""
    seen = set()
    at = parents.get(fid)
    while isinstance(at, str) and at in parents and at not in seen:
        if at == fid:
            return True
        seen.add(at)
        at = parents[at]
    return False


def _save(data: dict) -> None:
    write_json_atomic(_path(), data)


def _find(data: dict, fid: str) -> dict | None:
    return next((f for f in data["folders"] if f["id"] == fid), None)


def _require(data: dict, fid: str) -> dict:
    folder = _find(data, fid)
    if folder is None:
        raise PrismError("Folder not found.", code="folder_not_found", status_code=404)
    return folder


def _children(data: dict, parent: str | None) -> list[dict]:
    """The folders directly inside ``parent``, or the top ones for ``None``."""
    return [f for f in data["folders"] if f.get("parent") == parent]


def _depth(data: dict, folder: dict) -> int:
    """The folder's level; a top one is on level 1."""
    depth = 1
    while folder.get("parent"):
        folder = _require(data, folder["parent"])
        depth += 1
    return depth


def _subtree(data: dict, fid: str) -> tuple[set[str], int]:
    """The ids of the folder and everything below it, and how many levels that is."""
    ids, level, height = {fid}, [fid], 0
    while level:
        height += 1
        level = [f["id"] for f in data["folders"] if f.get("parent") in level]
        ids.update(level)
    return ids, height


def _place(folder: dict, parent: str | None) -> None:
    """Put the folder inside ``parent``; at the top the key is absent, as in a file from before subfolders."""
    if parent:
        folder["parent"] = parent
    else:
        folder.pop("parent", None)


def _refuse_taken_name(data: dict, name: str, parent: str | None, but: str | None = None) -> None:
    """Names are unique among the folders beside each other, case aside; elsewhere they may repeat."""
    if not any(f["id"] != but and f["name"].casefold() == name.casefold() for f in _children(data, parent)):
        return
    where = f" in '{_require(data, parent)['name']}'" if parent else ""
    raise PrismError(
        f"A folder named '{name}' already exists{where}.",
        code="folder_exists",
        status_code=409,
        hint="Pick a different name, or move the models into the existing folder.",
    )


def state() -> dict:
    """Everything the model list needs in one read: the folders in display order, who is in what, and how
    many levels there may be.

    One call rather than two because the list cannot draw either half on its own — a folder with no
    membership map is an empty box, and a map with no folders is a set of ids. Fetching them
    separately also made the list flicker through a state where every model looked unfiled.

    The folders are one alphabetical list, not a tree; picking the children of one parent out of it keeps
    their order.
    """
    data = _load()
    return {
        # Ties broken on the raw name so two folders differing only in accents keep a stable order.
        "folders": sorted(data["folders"], key=lambda f: (_sort_key(f.get("name")), f.get("name") or "")),
        "of": data["of"],
        "max_depth": MAX_DEPTH,
    }


def create(name: str, parent: str | None = None) -> dict:
    """A new folder at the top, or inside ``parent``."""
    with _LOCK:
        name = (name or "").strip()
        if not name:
            raise PrismError(
                "Folder name must not be empty.",
                code="invalid_name",
                hint="Give the folder a name — it is the only thing that tells it apart.",
            )
        data = _load()
        if parent and _depth(data, _require(data, parent)) >= MAX_DEPTH:
            raise PrismError(
                f"Folders go {MAX_DEPTH} levels deep, and '{_require(data, parent)['name']}' is on the last one.",
                code="folder_too_deep",
                status_code=409,
                hint="Create the folder one level further up.",
            )
        _refuse_taken_name(data, name, parent)
        folder = {"id": new_uid(), "name": name}
        _place(folder, parent)
        data["folders"].append(folder)
        _save(data)
        return folder


def rename(folder_id: str, name: str) -> dict:
    with _LOCK:
        name = (name or "").strip()
        if not name:
            raise PrismError("Folder name must not be empty.", code="invalid_name")
        data = _load()
        folder = _require(data, folder_id)
        _refuse_taken_name(data, name, folder.get("parent"), but=folder_id)
        folder["name"] = name
        _save(data)
        return folder


def move(folder_id: str, parent: str | None) -> dict:
    """Put a folder, with everything in it, inside ``parent`` — or at the top for ``None``."""
    with _LOCK:
        data = _load()
        folder = _require(data, folder_id)
        if folder.get("parent") == parent:
            return folder
        if parent:
            target = _require(data, parent)
            inside, height = _subtree(data, folder_id)
            if parent in inside:
                what = "itself" if parent == folder_id else "a folder inside it"
                raise PrismError(
                    f"'{folder['name']}' cannot be moved into {what}.", code="folder_into_itself", status_code=409
                )
            if _depth(data, target) + height > MAX_DEPTH:
                raise PrismError(
                    f"'{folder['name']}' does not fit into '{target['name']}': folders go {MAX_DEPTH} levels deep.",
                    code="folder_too_deep",
                    status_code=409,
                    hint="Take its subfolders out first, or choose a folder with fewer around it.",
                )
        _refuse_taken_name(data, folder["name"], parent, but=folder_id)
        _place(folder, parent)
        _save(data)
        return folder


def delete(folder_id: str) -> dict:
    """Remove a folder. **What is in it survives**, one level up: its folders and models go into the folder
    around it. From a top folder the models come back unfiled and its folders are top ones.

    A folder holds no data of its own, so deleting one must never be a way to lose a model. The dialog says
    so, and this is what makes the sentence true. Nor may it fail over a name: a folder moving up beside one
    of its own name gets a number.
    """
    with _LOCK:
        data = _load()
        folder = _require(data, folder_id)
        parent = folder.get("parent")
        rising = _children(data, folder_id)
        data["folders"] = [f for f in data["folders"] if f["id"] != folder_id]
        _number_taken_names(rising, beside=_children(data, parent))
        for f in rising:
            _place(f, parent)
        released = [db for db, fid in data["of"].items() if fid == folder_id]
        for db in released:
            if parent:
                data["of"][db] = parent
            else:
                del data["of"][db]
        _save(data)
        return {"folder": folder, "released": sorted(released)}


def _number_taken_names(rising: list[dict], beside: list[dict]) -> None:
    """Rename those of ``rising`` whose name one of ``beside`` has: "Bottles" becomes "Bottles (2)"."""
    there = {f["name"].casefold() for f in beside}
    taken = there | {f["name"].casefold() for f in rising}
    for f in rising:
        if f["name"].casefold() not in there:
            continue
        n = 2
        while f"{f['name']} ({n})".casefold() in taken:
            n += 1
        f["name"] = f"{f['name']} ({n})"
        taken.add(f["name"].casefold())


def assign(database: str, folder_id: str | None) -> dict:
    """Put a model in a folder, or (``folder_id=None``) take it out of whichever it is in."""
    with _LOCK:
        data = _load()
        if folder_id:
            _require(data, folder_id)
            data["of"][database] = folder_id
        else:
            data["of"].pop(database, None)
        _save(data)
        return {"database": database, "folder_id": folder_id or None}


# --------------------------------------------------------------------------- #
# Many changes as one
# --------------------------------------------------------------------------- #
class Arrangement:
    """The folders as they are, to be changed in many places and saved once (:func:`arranging`).

    Its callers file models by a rule of their own, unattended: a taken name gets a number instead of a refusal."""

    def __init__(self, data: dict) -> None:
        self._data = data

    def folder(self, fid: str | None) -> dict | None:
        return _find(self._data, fid) if fid else None

    def child(self, name: str, parent: str | None) -> dict | None:
        """The folder of that name directly inside ``parent`` (``None``: at the top), case aside."""
        key = name.strip().casefold()
        return next((f for f in _children(self._data, parent) if f["name"].casefold() == key), None)

    def has_room(self, parent: str) -> bool:
        """Whether ``parent`` may hold folders: it is not on the last level."""
        return _depth(self._data, _require(self._data, parent)) < MAX_DEPTH

    def inside(self, fid: str) -> set[str]:
        """The ids of the folder and of everything below it."""
        return _subtree(self._data, fid)[0]

    def folder_of(self, model: str) -> str | None:
        return self._data["of"].get(model)

    def file(self, model: str, fid: str) -> None:
        self._data["of"][model] = _require(self._data, fid)["id"]

    def make(self, name: str, parent: str | None) -> dict:
        folder = {"id": new_uid(), "name": name.strip()}
        _number_taken_names([folder], beside=_children(self._data, parent))
        _place(folder, parent)
        self._data["folders"].append(folder)
        return folder

    def rename(self, fid: str, name: str) -> bool:
        """Whether the folder has another name now."""
        folder = _require(self._data, fid)
        wanted = {"id": fid, "name": name.strip()}
        _number_taken_names([wanted], beside=[f for f in _children(self._data, folder.get("parent")) if f is not folder])
        changed = folder["name"] != wanted["name"]
        folder["name"] = wanted["name"]
        return changed

    def move(self, fid: str, parent: str) -> bool:
        """Put a folder with everything in it inside ``parent``; False, and nothing changed, where it does not fit."""
        folder = _require(self._data, fid)
        ids, height = _subtree(self._data, fid)
        if parent in ids or _depth(self._data, _require(self._data, parent)) + height > MAX_DEPTH:
            return False
        _number_taken_names([folder], beside=[f for f in _children(self._data, parent) if f is not folder])
        _place(folder, parent)
        return True

    def remove_empty(self, fid: str) -> bool:
        """Remove a folder with neither models nor folders in it; False when it has some."""
        if _children(self._data, fid) or fid in self._data["of"].values():
            return False
        self._data["folders"] = [f for f in self._data["folders"] if f["id"] != fid]
        return True


@contextmanager
def arranging(save: bool = True) -> Iterator[Arrangement]:
    """Change the folders in many places in one write: nobody sees it half done, and a block that raises changes
    nothing. ``save=False`` tries the changes out and keeps none of them."""
    with _LOCK:
        data = _load()
        yield Arrangement(data)
        if save:
            _save(data)


# --------------------------------------------------------------------------- #
# Model lifecycle — membership is keyed by name, so it has to follow one
# --------------------------------------------------------------------------- #
def rename_database(old: str, new: str) -> None:
    with _LOCK:
        data = _load()
        if old in data["of"]:
            data["of"][new] = data["of"].pop(old)
            _save(data)


def forget_database(name: str) -> None:
    """A deleted model leaves no membership behind — otherwise a later model of the same name would
    silently inherit the folder of a model nobody remembers."""
    with _LOCK:
        data = _load()
        if data["of"].pop(name, None) is not None:
            _save(data)


def snapshot_database(name: str) -> str | None:
    """The folder the model is filed in, if any."""
    return _load()["of"].get(name)


def restore_database(name: str, folder_id: str | None) -> None:
    """File the model where it was — unless that folder has been deleted meanwhile, which released it."""
    with _LOCK:
        data = _load()
        data["of"].pop(name, None)
        if folder_id and _find(data, folder_id) is not None:
            data["of"][name] = folder_id
        _save(data)


def copy(src: str, dst: str) -> None:
    """A duplicate lands beside its original, which is where a person looks for it."""
    with _LOCK:
        data = _load()
        fid = data["of"].get(src)
        if fid:
            data["of"][dst] = fid
            _save(data)
