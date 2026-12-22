"""The reviewers' doubts about a run's settings, read from its pilots' reviews for the pilots' release.

A reviewer inside a batch run is told what the run's profile settled for every product, each setting under a
tag ("[S1] Goal of the study …"), and writes its doubts about the settings themselves in one finding that
begins "Run settings:", each doubt starting with the tag of the setting it doubts (main/orchestration/
reviewFrame.ts). That line stands in every model of the run. Read across the pilots, before the followers
start, it says once which settings the reviewers doubted, and in how many pilots.

**Grouped by the reviewer's own tag, never by its words.** What each tag named is recorded with the review
(``frame_tags``); a doubt without a tag, or with one the review's record does not name, is shown apart. The
text of every doubt is the reviewer's. Nothing here judges a doubt or holds the run.

**Which review is a pilot's:** the latest on record for its model from the pilot's own chat. Another chat's
review (a person's, a later run's) is not the one the pilot's builder answered. A pilot without such a review,
or whose review was cut off or could not be read and has no such line, is listed as unread: it never counts
as a pilot without doubts.
"""
from __future__ import annotations

import re

from prism_lca.engine.review_log import MAX_REVIEW_CHARS, ReviewLogStore, review_findings

#: The finding that collects the doubts: a line that begins, after any heading, bullet and finding tag, with
#: exactly "Run settings:" — read with its bold markup taken out, wherever the markup stood. "Run settings are
#: overridden …" is a finding about the model.
_LINE = re.compile(
    r"^\s*(?:#{1,6}\s*)?(?:[-*+]\s+|\d{1,3}[.)]\s+)?(?:[*_]?\[F\d{1,3}\][*_]?\s*)?[*_]?Run settings[*_]?:[*_]?\s*(.*)$"
)
#: The doubts as a list under the line, for a reviewer that wrote nothing after "Run settings:".
_BULLET = re.compile(r"^\s*[-*+]\s+(.*)$")
#: A bullet that starts another finding ends that list.
_NEXT_FINDING = re.compile(r"^\s*(?:[-*+]\s+)?[*_]?\[F\d{1,3}\]")
#: The tags a doubt starts with: "[S3]", "[S3]/[S10]", "[S3], [S10]", "[S3] and [S10]".
_LEAD = re.compile(r"^\[S\d{1,2}\](?:\s*(?:/|,|&|\+|and)?\s*\[S\d{1,2}\])*")
_TAG = re.compile(r"\[(S\d{1,2})\]")
MAX_DOUBT_CHARS = 400


def doubts_of(review: str) -> list[dict] | None:
    """The doubts of a review's "Run settings:" finding, each ``{tags, text}`` in the reviewer's order; None
    when the review has no such line, and an empty list when it has one with no doubt in it (cut off after the
    label, or a tag alone): that says nothing, and is never the same as no line."""
    lines = [_unbold(line) for line in str(review or "").splitlines()]
    parts: list[str] | None = None
    for i, line in enumerate(lines):
        m = _LINE.match(line)
        if not m:
            continue
        parts = (parts or []) + [m.group(1)]
        if not m.group(1).strip():
            listed = False
            for nxt in lines[i + 1:]:
                if not nxt.strip():
                    if listed:
                        break
                    continue
                b = _BULLET.match(nxt)
                if not b or _NEXT_FINDING.match(nxt):
                    break
                listed = True
                parts.append(b.group(1))
    if parts is None:
        return None
    out: list[dict] = []
    for part in parts:
        for chunk in part.split(";"):
            chunk = re.sub(r"\s+", " ", chunk).strip()
            lead = _LEAD.match(chunk)
            tags = list(dict.fromkeys(_TAG.findall(lead.group(0)))) if lead else []
            text = (chunk[lead.end():] if lead else chunk).strip().lstrip(":.-\u2013\u2014 ").strip()
            if text:
                out.append({"tags": tags, "text": text[:MAX_DOUBT_CHARS]})
    return out


def is_settings_line(finding: str) -> bool:
    """Whether a finding is the one that collects the doubts about the run's settings."""
    return bool(_LINE.match(_unbold(finding)))


def _unbold(line: str) -> str:
    return re.sub(r"\*\*|__", "", line)


def _unread(entry: dict | None) -> str | None:
    """Why a review without the line says nothing about the settings; None when it read whole."""
    if entry is None:
        return "no_review"
    if entry.get("partial"):
        return "cut_off"
    if len(entry.get("review") or "") >= MAX_REVIEW_CHARS:
        return "too_long"
    if not review_findings(entry.get("review") or "")["tagged"]:
        return "unreadable"
    return None


def _most_named(group: dict) -> tuple[int, int]:
    """Most pilots first; among equals, the setting the reviewer read first."""
    return -len(group["pilots"]), min(int(t[1:]) for t in group["tags"])


def collect(pilots: list[dict]) -> dict:
    """The doubts of the given pilots' reviews per setting, and the pilots whose review said nothing readable.

    ``pilots``: ``{task_id, product, family, database, chat_id}``. Returns ``{pilots, read, settings, untagged,
    unread}``: ``settings`` one group per setting a reviewer doubted, ``{name, tags, pilots: [{task_id,
    product, family, doubts: [{text, also}]}]}``, most-named first; ``untagged`` the doubts no tag places, per
    pilot; ``unread`` the pilots without a review that could be read, each with ``why``. ``read`` counts the
    pilots whose review was read, with doubts or without.
    """
    databases = sorted({p["database"] for p in pilots if p.get("database")})
    logs = ReviewLogStore().lists(databases) if databases else {}
    groups: dict[str, dict] = {}
    untagged: list[dict] = []
    unread: list[dict] = []
    read = 0
    for p in pilots:
        who = {k: p.get(k) for k in ("task_id", "product", "family")}
        chat = p.get("chat_id")
        entries = [e for e in logs.get(p.get("database") or "", []) if chat and e.get("chat") == chat]
        entry = entries[-1] if entries else None
        doubts = doubts_of(entry.get("review") or "") if entry else None
        if not doubts:
            # Without a doubt read, only a whole review without the line is a pilot without doubts: a line with
            # no doubt in it says nothing, whether the review was cut off there or not.
            why = _unread(entry) or ("empty_line" if doubts == [] else None)
            if why:
                unread.append({**who, "why": why})
                continue
            doubts = []
        read += 1
        names = entry.get("frame_tags") or {}
        loose: list[str] = []
        for d in doubts:
            known = [t for t in d["tags"] if names.get(t)]
            if not known:
                # A tag the record does not name stays in the text, where the reader can see it.
                loose.append("".join(f"[{t}]" for t in d["tags"]) + (" " if d["tags"] else "") + d["text"])
                continue
            for t in known:
                g = groups.setdefault(names[t], {"name": names[t], "tags": [], "pilots": {}})
                if t not in g["tags"]:
                    g["tags"].append(t)
                also = [names[o] for o in known if o != t]
                g["pilots"].setdefault(p.get("task_id"), {**who, "doubts": []})["doubts"].append(
                    {"text": d["text"], "also": also})
        if loose:
            untagged.append({**who, "doubts": loose})
    settings = [{**g, "pilots": list(g["pilots"].values())} for g in sorted(groups.values(), key=_most_named)]
    return {"pilots": len(pilots), "read": read, "settings": settings, "untagged": untagged, "unread": unread}
