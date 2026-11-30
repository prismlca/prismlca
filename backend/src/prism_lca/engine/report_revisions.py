"""The earlier wordings of a chapter: what is kept when its text changes, and what one brings back.

A rewrite is the one operation on a chapter that destroys something its author may have spent an
afternoon on. One kept wording answered "what did it say before?" for the last step only — and the
step before that is the one people want once a run, a correction and a hand edit have followed each
other. So a chapter keeps its last `MAX` wordings, newest first, each with what it needs to stand
again exactly as it stood:

    {text, bindings, at, by, origin, accepted, review}

`bindings` are its pins: put back after a recalculation, a wording has to print the members it was
written about, and its indices may no longer say which those are. `at` is when it was replaced, `by`
who made it (`report_record.changed`). `origin` and `accepted` are the chapter's record while it had
this wording, so putting back the author's own text over a model's makes the chapter the author's
again, and the other way round. `review` is the record of points that described this wording — what
the second reader settled, and above all the typed numbers kept for the author: a wording put back
without them would stand in the report with numbers nobody decided about, and could be approved.

A wording is in the list once: stored again, it moves to the front. The text the chapter has now is
never in it. Chapters stored before the list carry one `previous` wording, which is read as the list's
only entry until the next text change writes the list out.
"""
from __future__ import annotations

from typing import Any

from prism_lca.engine import report_record

#: How many earlier wordings a chapter keeps. Enough to step back over a run, its corrections and a
#: few sittings of hand edits; a bound, because every one is a copy of the chapter in the report file.
MAX = 10


#: What a wording was judged by while it was the chapter's: its freshness record, the evidence it was
#: accepted with, the remarks stored with it and the fingerprint the summarising chapters compare
#: against. Kept with the wording so that taking a change back from outside the app restores the
#: chapter as it stood, open findings included (`judged_by`). The author putting a wording back is an
#: edit of theirs and is stamped against today instead (`report_edit.record`).
JUDGED_BY = ("based_on", "lookups", "findings", "written_sha")


def judged_by(entry: dict[str, Any]) -> dict[str, Any] | None:
    """The record an earlier wording carried, or None for one kept before records were kept with it."""
    kept = entry.get("judged_by")
    return dict(kept) if isinstance(kept, dict) else None


def listed(section: dict[str, Any]) -> list[dict[str, Any]]:
    """The chapter's earlier wordings, newest first — a wording kept before the list existed included."""
    kept = section.get("revisions")
    if isinstance(kept, list):
        return [e for e in kept if isinstance(e, dict) and str(e.get("text") or "").strip()]
    before = section.get("previous")
    if isinstance(before, dict) and str(before.get("text") or "").strip():
        return [{"text": before["text"], "at": before.get("at"), "bindings": before.get("bindings") or {}}]
    return []


def find(section: dict[str, Any], text: str) -> dict[str, Any] | None:
    """The earlier wording with exactly this text, if the chapter keeps one."""
    return next((e for e in listed(section) if e.get("text") == text), None)


def on_text_change(section: dict[str, Any], patch: dict[str, Any], pins: dict[str, Any] | None, now: str) -> dict[str, Any]:
    """What a text write does to the chapter's history — the fields to lay over it once the patch is in.

    `section` is the chapter as it stands before the write and `pins` the bindings it had. The wording
    being replaced goes to the front of the list with its record; a write of the text the chapter
    already has replaces nothing and makes nothing. A write that stores an earlier
    wording again without an acceptance of its own — the author putting it back — brings that
    wording's record with it; any other write that does not say how its text was accepted or who made
    it leaves no such claim standing (None removes the field).
    """
    was, new = str(section.get("text") or ""), str(patch.get("text") or "")
    entries = listed(section)
    back = next((e for e in entries if e.get("text") == new), None) if "accepted" not in patch else None
    if was.strip() and was != new:
        entries = [
            {
                "text": was,
                "at": now,
                "bindings": pins or {},
                "by": section.get("changed"),
                "origin": report_record.origin_fields(section),
                "accepted": report_record.acceptance(section),
                "review": _review_of(section.get("ai_review"), was),
                "judged_by": {key: section.get(key) for key in JUDGED_BY if key in section},
            },
            *[e for e in entries if e.get("text") != was],
        ]
    out: dict[str, Any] = {"revisions": [e for e in entries if e.get("text") != new][:MAX] or None, "previous": None}
    if back is not None and was != new:
        if isinstance(back.get("origin"), dict):
            out.update({key: back["origin"].get(key) for key in report_record.ORIGIN_FIELDS})
        out.update(accepted=back.get("accepted"), changed=back.get("by"))
        if "review" in back:
            # Its points come back with it, or none: the record the chapter carries meanwhile is about
            # another wording. An entry from before points were kept leaves the chapter's record alone —
            # it may still be the one that describes this text.
            out["ai_review"] = back["review"]
    elif was != new:
        out.update({key: None for key in ("accepted", "changed") if key not in patch})
    elif section.get("changed"):
        # The same text stored again (the editor saves when it loses focus): nobody made a new wording.
        out["changed"] = section["changed"]
    return out


def _review_of(review: Any, text: str) -> dict[str, Any] | None:
    """The record of points, if it describes exactly this text (`report_review.current_review`'s rule)."""
    from prism_lca.engine.report_store import text_version

    return review if isinstance(review, dict) and review.get("text_version") == text_version(text) else None


def clean(value: Any) -> list[dict[str, Any]]:
    """A revision list read from outside the store (a bundle): entries of the stored shape only, bounded."""
    out: list[dict[str, Any]] = []
    for entry in value if isinstance(value, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("text"), str) or not entry["text"].strip():
            continue
        if any(e["text"] == entry["text"] for e in out):
            continue
        origin = entry.get("origin") if isinstance(entry.get("origin"), dict) else None
        record = report_record.clean(
            {"accepted": entry.get("accepted"), "changed": entry.get("by"), "client": (origin or {}).get("client")}
        )
        out.append(
            {
                "text": entry["text"],
                "at": entry.get("at") if isinstance(entry.get("at"), str) else None,
                "bindings": entry.get("bindings") if isinstance(entry.get("bindings"), dict) else {},
                "by": record.get("changed"),
                "origin": (
                    {
                        "source": origin.get("source") if origin.get("source") in ("ai", "user") else None,
                        "model": origin.get("model") if isinstance(origin.get("model"), str) else None,
                        "client": record.get("client"),
                        "generated_at": origin.get("generated_at") if isinstance(origin.get("generated_at"), str) else None,
                    }
                    if origin
                    else None
                ),
                "accepted": record.get("accepted"),
                # Only a record that names this very text — any other would describe a wording it never saw.
                **({"review": _review_of(entry["review"], entry["text"])} if "review" in entry else {}),
                # The record the wording was judged by, in the store's own keys and nothing beside them.
                **(
                    {"judged_by": {key: entry["judged_by"][key] for key in JUDGED_BY if key in entry["judged_by"]}}
                    if isinstance(entry.get("judged_by"), dict)
                    else {}
                ),
            }
        )
    return out[:MAX]
