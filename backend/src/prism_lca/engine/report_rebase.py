"""A written chapter's placeholders restated in today's positions, for the writer who updates it.

A placeholder names a member by position — `hotspots.0` — and the chapter's pins say which member
each position meant when the sentence was written (`report_bindings.bindings_for`). After a
recalculation the two part ways: the lorry is pinned at `hotspots.0` and stands at `hotspots.2`
today. Printing does not mind; the pin finds the lorry. A writer updating the chapter does: the
brief's facts list today's order, so a new sentence citing `hotspots.0` means the box while an
untouched sentence citing `hotspots.0` means the lorry, and one map of pins cannot hold both.

So an update is handed the chapter rebased: every pinned path rewritten to the position its member
holds today. Text and facts then speak one set of coordinates, the rebased chapter prints exactly
what the stored one prints, and the updated text is bound by position like any fresh write — the
pin of an untouched sentence comes out naming the member it named before.

A pinned member that is no longer in the results has no position today. Its token is marked
``{{gone:…}}``: a path no data has, so the contract refuses a chapter that still carries it, and the
sentence about the vanished member has to be rewritten instead of quietly printing whoever took its
place.
"""
from __future__ import annotations

import re
from typing import Any

from prism_lca.engine.report_bindings import identity_matches, ranked_splits
from prism_lca.engine.report_tokens import PLACEHOLDER, lookup, paths_in_token

#: Marks a token whose pinned member has left the results. Not a path, so it never resolves.
GONE_PREFIX = "gone:"

#: One path inside a token — the same characters the placeholder pattern allows for a path.
_PATH = re.compile(r"[A-Za-z0-9_.\-\[\]]+")


def today(path: str, data: dict[str, Any], bindings: dict[str, dict[str, Any]]) -> str | None:
    """`path` with every pinned ranked index replaced by its member's position today — None when a
    member it crosses is gone.

    The walk `report_bindings._bound_walk` makes, outermost level first and each one entered through
    the member its own pin names, recording where that member stands instead of only fetching it. A
    level without a pin is read by position, as printing reads it, and keeps its index.
    """
    splits = ranked_splits(path)
    if not splits:
        return path
    node: Any = data
    walked = ""  # the original path up to the level last entered
    moved = ""  # the same prefix in today's positions
    for head, index, _rest in splits:
        step = head[len(walked) + 1 :] if walked else head
        items = lookup(step, node) if step else node
        pin = bindings.get(f"{head}.{index}")
        position: int | None = index
        if pin:
            members = items if isinstance(items, (list, tuple)) else []
            position = next((i for i, item in enumerate(members) if identity_matches(item, pin)), None)
            if position is None:
                return None
        node = lookup(str(position), items) if isinstance(items, (list, tuple)) else None
        if node is None:
            if pin:
                return None
            # Nothing pinned here and nothing at the place: the path prints a gap today as it is, and
            # it stays as it is from here on — what is gone is only ever said of a pinned member.
            return (f"{moved}{head[len(walked):]}" if walked else head) + path[len(head) :]
        moved = f"{moved}{head[len(walked):]}.{position}" if walked else f"{head}.{position}"
        walked = f"{head}.{index}"
    return moved + path[len(walked) :]


def rebase(text: str, data: dict[str, Any], bindings: dict[str, dict[str, Any]] | None) -> str:
    """The text with every placeholder pointing where its pins point, in today's positions."""
    if not bindings or not text:
        return text or ""

    def token(m: re.Match[str]) -> str:
        inner = m.group(1)
        paths = paths_in_token(inner)
        moved: dict[str, str] = {}
        for path in paths:
            now = today(path, data, bindings)
            if now is None:
                return "{{" + GONE_PREFIX + inner + "}}"
            if now != path:
                moved[path] = now
        if not moved:
            return m.group(0)
        # One pass over the token, so two members that swapped places cannot swap back.
        return "{{" + _PATH.sub(lambda p: moved.get(p.group(0), p.group(0)), inner) + "}}"

    return PLACEHOLDER.sub(token, text)


def rebase_key(key: str, data: dict[str, Any], bindings: dict[str, dict[str, Any]] | None) -> str | None:
    """A key of the chapter's freshness record — a path, a binding key or a derivation token — in
    today's positions, or None when a member it names is gone."""
    moved: dict[str, str] = {}
    for path in paths_in_token(key):
        now = today(path, data, bindings or {})
        if now is None:
            return None
        if now != path:
            moved[path] = now
    return _PATH.sub(lambda p: moved.get(p.group(0), p.group(0)), key) if moved else key


def rebase_keys(entries: dict[str, Any], data: dict[str, Any], bindings: dict[str, dict[str, Any]] | None) -> dict[str, Any]:
    """A map keyed by paths, binding keys or ranked-list heads, re-keyed into today's positions; an entry
    about a member that is gone is dropped."""
    moved: dict[str, Any] = {}
    for key, entry in entries.items():
        now = rebase_key(str(key), data, bindings)
        if now is not None:
            moved[now] = entry
    return moved


def rebase_record(record: Any, data: dict[str, Any], bindings: dict[str, dict[str, Any]] | None) -> Any:
    """The chapter's freshness record (`based_on`) with its per-position entries in today's positions.

    A rebased text is stored with a fresh record keyed by today's positions, so whatever is kept from the
    old record has to be keyed the same way — the box's old rank must land under the path that cites the
    box today, or the finding about it is filed under a path the text no longer has and disappears. An
    entry about a member that is gone is dropped: nothing in a rebased text cites it any more.
    """
    if not isinstance(record, dict) or not bindings:
        return record
    out = dict(record)
    # The leaders are keyed by ranked list; a list inside a pinned member moves with it.
    for part in ("bands", "ranks", "leaders"):
        entries = record.get(part)
        if isinstance(entries, dict):
            out[part] = rebase_keys(entries, data, bindings)
    return out


__all__ = ["GONE_PREFIX", "rebase", "rebase_key", "rebase_keys", "rebase_record", "today"]
