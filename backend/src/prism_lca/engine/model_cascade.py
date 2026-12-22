"""Carrying a rename or a deletion of a model through everything filed under its name.

By the time this runs the model itself has its new name, or is gone, and that is not taken back: a second
attempt under the old name would find no model. So one part that fails (a full disk, a file that stays locked)
must not keep the others from following. :func:`walk` goes on with the rest and says which parts failed;
:func:`rename_warning` and :func:`delete_warning` tell the caller what that means and how it is put right.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable

from prism_lca.engine import model_names
from prism_lca.engine.bootstrap import get_bd
from prism_lca.errors import PrismError

_logger = logging.getLogger(__name__)

#: One part of a cascade: its name and the step to run.
Part = tuple[str, Callable[[], object]]


def walk(operation: str, parts: Iterable[Part], done: Callable[[str], None] | None = None) -> list[str]:
    """Run every part in order; returns one ``"<part> (<reason>)"`` per part that failed, each logged with its
    traceback. ``done`` is told each part's name when it is over, failed or not."""
    failed: list[str] = []
    for name, step in parts:
        try:
            step()
        except Exception as exc:  # noqa: BLE001 - reported at the end; the other parts must still follow
            _logger.exception("%s: %s failed", operation, name)
            # The system's reason without the path it adds; the log has both.
            reason = getattr(exc, "strerror", None) or str(exc) or type(exc).__name__
            failed.append(f"{name.replace('_', ' ')} ({reason})")
        if done is not None:
            done(name)
    return failed


#: On the model's registry entry while some of its data is filed under another name: that name.
LEFT_UNDER_KEY = "prism_left_under"


def note_left_under(database: str, old: str | None) -> None:
    """Remember that some of the model's data stayed under ``old``, or with None that all of it is together."""
    bd = get_bd()
    meta = bd.databases[database]
    if meta.get(LEFT_UNDER_KEY) == old:
        return
    if old is None:
        del meta[LEFT_UNDER_KEY]
    else:
        meta[LEFT_UNDER_KEY] = old
    try:
        bd.databases.flush()
    except OSError:  # known until the app closes; the rename itself is done
        _logger.exception("model rename: could not note what stayed under the old name")


def assert_new_name(database: str, name: str) -> None:
    """Refuse a name no model may be given today (``model_names``) — except the one some of the model's data
    is still under: an older name may hold a slash, and the way back has to stay open."""
    left_under = (get_bd().databases.data.get(database) or {}).get(LEFT_UNDER_KEY)
    if name.strip() != left_under:
        model_names.assert_allowed(name)


def rename_warning(old: str, new: str, failed: list[str]) -> str | None:
    """What did not follow a rename, and the way back; None when everything did.

    Renaming back is that way: each store that followed moves back, and one that did not has nothing under
    the new name to move, so all of them meet under the old one. What the app itself writes under the new name
    in between (tag groups, the view, chats) those stores merge, with what stayed behind first; other work done there, a report or a study
    text, would replace the part that stayed behind, hence "before changing anything"."""
    if not failed:
        return None
    return (
        f"The model is now called '{new}', but some of its data is still filed under '{old}': {'; '.join(failed)}. "
        f"Nothing is lost. Before changing anything in the model, rename it back to '{old}': that brings its data "
        "together again. Then the rename can be tried once more."
    )


def delete_warning(name: str, failed: list[str]) -> str | None:
    """What a deletion left behind, and how it goes; None when nothing was left."""
    if not failed:
        return None
    left = f"The model '{name}' is deleted, but some of its data could not be removed: {'; '.join(failed)}."
    try:
        model_names.assert_allowed(name)
    except PrismError:
        return left  # an older name no model can be given any more: nobody inherits it, and none can be made
    return (
        f"{left} Another model given this name would take it over. To remove it, create an empty model with this "
        "name and delete it again."
    )
