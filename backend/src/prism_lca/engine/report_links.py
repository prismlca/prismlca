"""A chapter's placeholders, one entry per occurrence: what each prints today and what it stands for.

The reader of a chapter's source sees `{{contributions.0.groups.2.share_text}}`; the page shows
"62.0 %". Which member that is, whether the sentence is pinned to it, what a derivation's operands
are and what a cross-reference points at is what this module says — for someone who edits the source
and cannot open the app's own "what does it say" view.

The source is handed over in today's positions (`report_rebase`), while the answers come from the
chapter as stored, through its pins: the same resolution the document makes, so an entry prints what
the page prints. The two texts hold the same placeholders in the same order — rebasing rewrites paths
inside tokens and nothing else — which is how an entry gets today's spelling and the stored meaning.
"""
from __future__ import annotations

from typing import Any

from prism_lca.engine import report_bindings as rb
from prism_lca.engine.report_rebase import GONE_PREFIX
from prism_lca.engine.report_tokens import (
    PLACEHOLDER,
    RANK_PREFIX,
    paths_in_token,
    render_value,
    unfence,
)


def _kind(token: str) -> str:
    if token.startswith("ref:"):
        return "reference"
    if token.startswith(RANK_PREFIX):
        return "rank"
    return "derivation" if token.endswith(")") else "value"


def _member(token: str, data: dict[str, Any], lang: str, bindings: dict[str, Any]) -> dict[str, Any]:
    """`member` and `pinned` for one stored token, exactly as the app's own view names them."""
    part = rb.explain("{{" + token + "}}", data, lang, bindings)[0]
    return {k: part[k] for k in ("member", "pinned") if k in part}


def _operand(stored: str, today: str | None, data: dict[str, Any], lang: str, bindings: dict[str, Any]) -> dict[str, Any]:
    value = rb.bound_lookup(stored, data, bindings)
    entry: dict[str, Any] = {
        "path": today if today is not None else stored,
        "prints": "" if value is None else render_value(value, lang, raw=True),
    }
    if value is None:
        entry["missing"] = True
    unit = rb.bound_unit_of(stored, data, bindings)
    if unit:
        entry["unit"] = unit
    entry.update(_member(stored, data, lang, bindings))
    return entry


def tokens_of(text: str) -> list[str]:
    """The placeholder tokens of a text in reading order, as the resolver sees them."""
    return [m.group(1) for m in PLACEHOLDER.finditer(unfence(text or ""))]


def links(
    stored_text: str,
    today_text: str,
    data: dict[str, Any],
    lang: str,
    bindings: dict[str, dict[str, Any]] | None,
    targets: dict[str, dict[str, str]] | None = None,
) -> list[dict[str, Any]]:
    """One entry per placeholder occurrence of the chapter, in reading order.

    `stored_text` and `bindings` are the chapter as kept; `today_text` is the same text rebased into
    today's positions, and its spelling is the one an entry carries as `token`. `targets` maps a
    reference label to what it points at (`{"kind", "shows", "chapter"}`).
    """
    bindings = bindings or {}
    stored = tokens_of(stored_text)
    today = tokens_of(today_text)
    if len(today) != len(stored):
        # Cannot happen while rebasing only rewrites paths; if it ever does, the stored spelling is
        # the honest one — it is what the answers below are about.
        today = stored
    out: list[dict[str, Any]] = []
    for was, now in zip(stored, today, strict=True):
        printed, missing = rb.resolve("{{" + was + "}}", data, lang, bindings, plain=True)
        kind = _kind(was)
        entry: dict[str, Any] = {"token": "{{" + now + "}}", "kind": kind, "prints": printed}
        if missing:
            entry["missing"] = True
            reason = str(missing[0]).partition(" — ")[2]
            if reason:
                entry["why"] = reason
        if now.startswith(GONE_PREFIX):
            # The pinned member has left the results: there is no position to restate it in.
            entry["gone"] = True
        if kind == "reference":
            target = (targets or {}).get(was[4:].strip())
            if target:
                entry["target"] = target
            elif targets is not None:
                entry["missing"] = True
                entry["why"] = "nothing in this report carries that label"
        elif kind == "derivation":
            now_paths = paths_in_token(now) if not now.startswith(GONE_PREFIX) else []
            was_paths = paths_in_token(was)
            entry["operands"] = [
                _operand(path, now_paths[i] if i < len(now_paths) else None, data, lang, bindings)
                for i, path in enumerate(was_paths)
            ]
        else:
            entry.update(_member(was, data, lang, bindings))
        out.append(entry)
    return out


__all__ = ["links", "tokens_of"]
