"""The tag, scenario, parameter-group and tag-group files as a pass over many models reads them: parsed once, again
only when a file changed, and grouped by model.

Responsible for sharing one parse of those files between the reads of one pass over the models. The model
index compares its models in short holds, and in every hold the fingerprint reader (engine/model_fingerprint.py)
and the stamps (engine/fingerprint_witness.py) need the first three, grouped by model. When every one of ten thousand
models carries tags, the tag file is nine megabytes and takes a sixth of a second to parse — read twice per hold,
that is more than the hold itself.

A file counts as unchanged while its inode, size and modification time are: every store writes by atomic replace
(``_store.write_json_atomic``), a new file each time, so no write goes unseen. What a :class:`StoreFiles` returns is
shared by every reader of the pass and must not be changed. One lives as long as the pass that made it, so nothing
stays in memory after it.
"""
from __future__ import annotations

import os
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from prism_lca.engine import parameter_groups
from prism_lca.engine.scenarios import ScenarioStore
from prism_lca.engine.tag_groups import TagGroupStore
from prism_lca.engine.tags import TagStore


def file_mark(path: os.PathLike | str) -> list | None:
    """A file's inode, size and modification time, or None when there is none: equal marks, same content."""
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_ino, st.st_size, st.st_mtime_ns]


def under_every_prefix(keys: Iterable[str]) -> dict[str, list[str]]:
    """Each ``database/code`` key under every prefix it has before one of its slashes: a model's keys are those
    under its name, and a model name or a code may hold a slash itself. A key too many under a name is weeded out
    by whoever checks the model's codes."""
    out: dict[str, list[str]] = {}
    for key in keys:
        at = key.find("/")
        while at != -1:
            out.setdefault(key[:at], []).append(key)
            at = key.find("/", at + 1)
    return out


def _by_database(entries: Iterable[dict]) -> dict[str | None, list[dict]]:
    out: dict[str | None, list[dict]] = {}
    for entry in entries:
        out.setdefault(entry.get("database"), []).append(entry)
    return out


class StoreFiles:
    """The files of the active workspace for one pass over many models (see the module docstring)."""

    def __init__(self) -> None:
        self._parsed: dict[str, tuple[tuple[str, list], Any]] = {}

    def tags(self) -> tuple[dict[str, list[dict]], dict[str, list[str]]]:
        """The tag map (``TagStore.load_map``) and its keys under every prefix (:func:`under_every_prefix`)."""
        store = TagStore()
        return self._read("tags", store._path(), store.load_map, lambda data: (data, under_every_prefix(data)))

    def scenarios_by_model(self) -> dict[str | None, list[dict]]:
        """Every scenario, under the model it belongs to."""
        store = ScenarioStore()
        return self._read("scenarios", store._path(), store._load, lambda data: _by_database(data.values()))

    def parameter_groups_by_model(self) -> dict[str | None, list[dict]]:
        """Every model's parameter groups, each as ``parameter_groups.list_groups`` gives them."""
        return self._read("parameter_groups", parameter_groups._path(), parameter_groups.list_all,
                          parameter_groups.by_database)

    def tag_groups_by_model(self) -> dict[str, list[dict]]:
        """Every model's tag groups as stored. The caller holds the project lock: reading the file may split an old
        one (tag_groups.py)."""
        store = TagGroupStore()
        return self._read("tag_groups", store._path(), store.stored_by_model, lambda data: data)

    def _read(self, name: str, path: Path, load: Callable[[], Any], group: Callable[[Any], Any]) -> Any:
        # The mark before the read: a file replaced in between is read new and kept under the old mark, which the
        # next look no longer matches — read again, never kept too long.
        mark = file_mark(path)
        hit = self._parsed.get(name)
        if mark is not None and hit is not None and hit[0] == (str(path), mark):
            return hit[1]
        value = group(load())
        if mark is not None:
            self._parsed[name] = ((str(path), mark), value)
        return value
