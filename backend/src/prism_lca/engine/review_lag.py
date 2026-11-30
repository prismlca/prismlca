"""How far a model's build has run past its latest review: the in-app assistant's structural changes since.

The chat's health check says a review is due once the assistant has built or restructured a model further than
its latest review reaches (frontend ``ai/tools/groups/reviewDue.ts`` holds the thresholds and the sentence). This
module supplies the one number that needs the whole audit log: how many structural changes the in-app assistant
made to the model since the review was recorded — or at all, when none is on record.

**Structural** is a process created or deleted and an input added or removed. Amounts, formulas, comments, tags and
parameters are edits a review does not need to see again, and counting them would ask for a second paid review
after every round of fixes.

**The in-app assistant** is ``source == "ai"`` without a ``client``: an external MCP client writes with the same
source and names itself in ``client``, and a model it built is not one the chat has changed.

**Counted over the whole log, here and not in the frontend**, because the audit endpoint keeps only the newest
lines of a model — its comments, formulas and report chapters can fill that window and push the build out of it.
A line is the model's own when its ``database`` names it, resolved through the rename timeline as
``audit_store.attributed_to`` does; a line that names the model only as the source of a copy into another model
(``related``) is a change in the other model.

An undo is not subtracted: its line names what it took back only in prose, and the log is never attributed by
prose. A change undone after a review can therefore still count towards the next one.
"""
from __future__ import annotations

from datetime import datetime

from prism_lca.engine import audit_store
from prism_lca.engine.review_log import ReviewLogStore

#: The audit actions that change a model's structure. Pinned by tests/test_review_lag.py through the API.
STRUCTURAL = frozenset({"create_activity", "delete_activity", "add_exchange", "remove_exchange"})


def _moment(value: object) -> datetime | None:
    """An ISO stamp as an aware datetime — the audit writes ``+00:00``, the review log ``Z``."""
    if not isinstance(value, str):
        return None
    try:
        at = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return at if at.tzinfo is not None else None


def review_lag(database: str) -> dict:
    """``{"reviews": n, "latest": <created of the newest review> | None, "structural_changes": k}``."""
    reviews = ReviewLogStore().list(database)
    latest = reviews[-1].get("created") if reviews else None
    since = _moment(latest)
    timeline = audit_store.lifecycle()
    changes = 0
    for entry in audit_store.load():
        if entry.get("action") not in STRUCTURAL or entry.get("source") != "ai" or entry.get("client"):
            continue
        if since is not None:
            at = _moment(entry.get("timestamp"))
            # The review log stamps whole seconds, the audit microseconds: a line from the second the review was
            # recorded in is taken as before it, never as a change the review missed.
            if at is None or at.replace(microsecond=0) <= since:
                continue
        # The model's own lines only: the copy source (`related`) and a project-wide list (`databases`) are
        # left out before the attribution, so only the `database` field can make the line this model's.
        own = {k: v for k, v in entry.items() if k not in ("related", "databases")}
        if audit_store.attributed_to(own, database, timeline):
            changes += 1
    return {"reviews": len(reviews), "latest": latest, "structural_changes": changes}
