"""From a printed figure or a name back to the placeholders that print it — and the whole catalogue.

A reader of the printed chapter sees "62.0 %" and "glass bottle"; whoever edits the source needs
`{{contribution.groups.2.share_text}}`. This is the search in that direction, in today's positions:
a typed number is matched against what every value of the report prints (`report_printed`, the index
the gate judges typed figures with, so a hit here is a placeholder the gate accepts for that figure),
a name against the members of the report's lists, and anything else against the paths themselves.

The catalogue is the same list unfiltered: every path a sentence can cite, with what it prints and
whose value it is. It is cut by `under` and paged, because a sixteen-indicator comparison holds
thousands of values and nobody reads them in one answer — and a page ends where it would outgrow an
answer, whatever `limit` asked for, with `more` saying where it goes on.
"""
from __future__ import annotations

import math
import re
from typing import Any

from prism_lca.engine import report_bindings as rb
from prism_lca.engine import report_portions, report_printed
from prism_lca.engine.report_tokens import lookup, render_value, unit_of

#: Not placeholder material: logs that renumber with every entry, the figure's own node list, and the
#: translation bookkeeping. The same roots the writer's path list and the printed index leave out.
_SKIP_ROOTS = frozenset({"looked_up", "web_research", "review", "translations", "system_model", "method_references"})
_SKIP_PATHS = frozenset({"health.findings"})
#: Free text a chapter paraphrases instead of printing, and positions that are no figure about a member.
_SKIP_KEYS = frozenset({"description", "classification", "comment", "index", "order", "rank"})
#: The fields that name a member, most name-like first.
_NAME_KEYS = ("label", "name", "method_label", "key", "flow")

#: A typed figure: an optional sign, the digits with their separators, and what follows as its unit.
_NUMBER = re.compile(r"^\s*([+\-−]?)\s*(\d[\d.,   ]*(?:[eE][+\-]?\d+)?)\s*(.*?)\s*$")

DEFAULT_LIMIT = 200
MAX_LIMIT = 1000
_MEMBERS = 8
_NUMBER_MATCHES = 20
_TEXT_CHARS = 90


def _name_of(node: Any) -> str:
    if not isinstance(node, dict):
        return ""
    for key in _NAME_KEYS:
        value = node.get(key)
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def catalogue(data: dict[str, Any], lang: str) -> list[dict[str, Any]]:
    """Every path a sentence can cite: `{placeholder, prints, kind, of?, unit?}` in the data's own order.

    `kind` is "number" (a value or a ready-made `…_text`), "name" (the field that names a member) or
    "text" (anything else a placeholder would print — a study paragraph, a unit, a date). `of` is the
    member the value belongs to, outermost first where lists nest ("climate change › Packaging").
    """
    out: list[dict[str, Any]] = []

    def add(path: str, value: Any, key: str, trail: tuple[str, ...], parent: Any) -> None:
        entry: dict[str, Any] = {"placeholder": "{{" + path + "}}"}
        if isinstance(value, bool):
            entry.update(prints=render_value(value, lang, raw=True), kind="text")
        elif isinstance(value, (int, float)):
            if not math.isfinite(float(value)):
                return
            entry.update(prints=render_value(value, lang, raw=True), kind="number")
            unit = unit_of(path, data)
            if unit:
                entry["unit"] = unit
        elif isinstance(value, str):
            if not value.strip():
                return
            if key.endswith("_text"):
                entry.update(prints=value, kind="number")
            elif key in _NAME_KEYS and _name_of(parent) == value.strip():
                entry.update(prints=value, kind="name")
            else:
                shown = value if len(value) <= _TEXT_CHARS else value[: _TEXT_CHARS - 1].rstrip() + "…"
                entry.update(prints=shown, kind="text")
                if len(value) > _TEXT_CHARS:
                    entry["paragraph"] = True
        else:
            return
        # A member's own name closes the trail it was walked under; its name entry belongs to the rest.
        own = entry["kind"] == "name" and bool(trail) and trail[-1] == str(value).strip()
        owner = trail[:-1] if own else trail
        if owner:
            entry["of"] = " › ".join(owner)
        out.append(entry)

    def walk(node: Any, prefix: str, key: str, trail: tuple[str, ...], parent: Any) -> None:
        if prefix in _SKIP_PATHS:
            return
        if isinstance(node, dict):
            for child_key, value in node.items():
                if child_key in _SKIP_KEYS or (not prefix and child_key in _SKIP_ROOTS):
                    continue
                walk(value, f"{prefix}.{child_key}" if prefix else str(child_key), str(child_key), trail, node)
        elif isinstance(node, (list, tuple)):
            if node and all(not isinstance(v, (dict, list, tuple)) for v in node):
                # A list of plain values prints as one joined string (a method's path).
                add(prefix, " / ".join(str(v) for v in node), key, trail, parent)
                return
            for i, value in enumerate(node):
                name = _name_of(value)
                walk(value, f"{prefix}.{i}", key, (*trail, name) if name else trail, parent)
        elif node is not None and prefix:
            add(prefix, node, key, trail, parent)

    # The first breakdown dimension is `contributions` itself, filed a second time by its name.
    dims = data.get("breakdown_dimensions") or []
    alias = f"contributions_by_dimension.{dims[0]}" if dims else None
    walk(data, "", "", (), None)
    return [e for e in out if not (alias and e["placeholder"].startswith("{{" + alias + "."))]


def line(entry: dict[str, Any]) -> str:
    """One catalogue entry as a line: the placeholder, what it prints, its unit and whose value it is."""
    if entry["kind"] == "name":
        said = f"prints the name “{entry['prints']}”"
    elif entry.get("paragraph"):
        said = f"prints a paragraph: “{entry['prints']}”"
    else:
        said = f"prints “{entry['prints']}”"
    unit = f" [{entry['unit']}]" if entry.get("unit") else ""
    owner = f" — {entry['of']}" if entry.get("of") else ""
    return f"{entry['placeholder']} {said}{unit}{owner}"


def _declaration(member_path: str) -> str | None:
    """`{{rank:…}}` for a member of a size-ordered list — the token that names it as a rank claim."""
    token = f"rank:{member_path}"
    return "{{" + token + "}}" if rb.rank_claim(token) else None


def _members(entries: list[dict[str, Any]], needle: str, data: dict[str, Any]) -> list[dict[str, Any]]:
    """The members whose name contains the query, each with the placeholder that prints its name and
    the values that belong to it."""
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for entry in entries:
        if entry["kind"] != "name" or needle not in entry["prints"].casefold():
            continue
        member = entry["placeholder"][2:-2].rsplit(".", 1)[0]
        if member in seen:
            continue
        seen.add(member)
        prefix = "{{" + member + "."
        values = [
            {k: e[k] for k in ("placeholder", "prints", "unit") if k in e}
            for e in entries
            if e["kind"] == "number" and e["placeholder"].startswith(prefix) and "." not in e["placeholder"][len(prefix) : -2]
        ]
        hit: dict[str, Any] = {"name": entry["prints"], "prints_the_name": entry["placeholder"], "values": values}
        if entry.get("of"):
            hit["of"] = entry["of"]
        declares = _declaration(member) if isinstance(lookup(member, data), dict) else None
        if declares:
            hit["as_rank_claim"] = declares
        out.append(hit)
    # The member a writer would cite first: the exact name before a name that merely contains the
    # query, and the short path (`contribution.groups.0`) before its longer copies per variant.
    out.sort(key=lambda h: (h["name"].casefold() != needle, len(h["prints_the_name"])))
    return out


def owners(entries: list[dict[str, Any]]) -> dict[str, str]:
    """Whose value each placeholder of the catalogue prints, outermost first: the indicator, the
    variant where the value is another variant's than the reference one's, then the member.

    The member's name alone does not say which value it is: a comparison prints "Raw materials" once
    per indicator and per variant, and several of those shares differ by a few tenths of a percent.
    """
    return {e["placeholder"]: e["of"] for e in entries if e.get("of")}


def _number_matches(
    data: dict[str, Any], lang: str, sign: str, typed: str, rest: str, whose: dict[str, str]
) -> tuple[list[dict], list[dict]]:
    """Placeholders that print the typed figure exactly, and those close to it (never the same list)."""
    symbol = "%" if rest.startswith("%") else None
    claim = report_printed.claim(report_printed.index(data, lang), typed.strip(), sign, symbol, lang)

    def shown(e: report_printed.Printed) -> dict[str, Any]:
        entry: dict[str, Any] = {
            "placeholder": "{{" + e.path + "}}",
            "prints": f"{e.prints} %" if e.own_percent else e.prints,
        }
        of = whose.get(entry["placeholder"]) or e.label
        if of:
            entry["of"] = of
        if e.unit and not e.own_percent:
            entry["unit"] = e.unit
        return entry

    exact = sorted(claim.exact, key=lambda e: (len(e.path), e.path))
    return [shown(e) for e in exact], [shown(e) for e in claim.near[:5]]


def _fitted(lines: list[str], budget: int | None) -> list[str]:
    """The first lines that fit into `budget` characters as the list is sent — at least one."""
    if budget is None:
        return lines
    spent = 1  # the list's brackets and separators: one character per line plus one
    for count, text in enumerate(lines):
        spent += report_portions.size(text) + 1
        if count and spent > budget:
            return lines[:count]
    return lines


def find(
    data: dict[str, Any],
    lang: str,
    query: str = "",
    *,
    in_text: list[dict[str, Any]] | None = None,
    whole: bool = False,
    under: str = "",
    offset: int = 0,
    limit: int = DEFAULT_LIMIT,
    budget: int | None = None,
) -> dict[str, Any]:
    """Answer one search: a number, a name, a path fragment — or, with `whole`, the catalogue.

    `in_text` are a chapter's own placeholder occurrences (`report_links.links`): a figure the chapter
    prints through a derivation is in no index, and the occurrence that prints it is the best answer.
    `budget` is the characters a catalogue page may take; the page ends before it, never before its
    first entry.
    """
    entries = catalogue(data, lang)
    query = (query or "").strip()
    limit = max(1, min(int(limit or DEFAULT_LIMIT), MAX_LIMIT))
    offset = max(0, int(offset or 0))
    if whole or not query:
        prefix = "{{" + under.strip().strip(".")
        listed = [e for e in entries if e["placeholder"].startswith(prefix)] if under.strip() else entries
        if query:
            needle = query.casefold()
            listed = [
                e for e in listed
                if needle in e["placeholder"].casefold() or needle in e["prints"].casefold()
                or needle in str(e.get("of") or "").casefold()
            ]
        roots: dict[str, int] = {}
        for e in listed:
            root = e["placeholder"][2:-2].split(".", 1)[0]
            roots[root] = roots.get(root, 0) + 1
        page = _fitted([line(e) for e in listed[offset : offset + limit]], budget)
        out: dict[str, Any] = {
            "total": len(listed),
            "offset": offset,
            "entries": page,
            "roots": roots,
        }
        if offset + len(page) < len(listed):
            out["more"] = (
                f"{len(listed) - offset - len(page)} further entries: pass offset={offset + len(page)}, "
                'or narrow with under="<root or path>" (the counts per root are in `roots`).'
            )
        return out

    number = _NUMBER.match(query)
    if number and any(ch.isdigit() for ch in number.group(2)):
        sign, typed, rest = number.group(1), number.group(2), number.group(3)
        exact, near = _number_matches(data, lang, sign, typed, rest, owners(entries))
        written = f"{'-' if sign in ('-', '−') else ''}{typed.strip()}"
        # Parameter values are in no printed index (their own rule reads every written form of them).
        exact += [
            {k: e[k] for k in ("placeholder", "prints", "of", "unit") if k in e}
            for e in entries
            if e["kind"] == "number" and e["placeholder"].startswith("{{parameters.") and e["prints"] == written
        ]
        answer: dict[str, Any] = {"query": query, "matches": exact[:_NUMBER_MATCHES]}
        if len(exact) > _NUMBER_MATCHES:
            answer["matches_total"] = len(exact)
        occurrences = [
            {k: link[k] for k in ("token", "prints", "kind", "member") if k in link}
            for link in in_text or []
            if typed.strip() in str(link.get("prints") or "")
        ]
        if occurrences:
            answer["in_this_chapter"] = occurrences
        if near:
            answer["close_but_not_equal"] = near
        if not exact and not occurrences:
            answer["note"] = (
                "No placeholder of this report prints that figure"
                + (" — the ones listed are close, not equal; check which quantity is meant." if near else ".")
            )
        return answer

    needle = query.casefold()
    members = _members(entries, needle, data)
    answer = {"query": query, "matches": members[:_MEMBERS]}
    if len(members) > _MEMBERS:
        answer["note"] = f"{len(members)} members carry that name; the first {_MEMBERS} are listed — narrow the query."
    if not members:
        paths = [
            {k: e[k] for k in ("placeholder", "prints", "of", "unit") if k in e}
            for e in entries
            if needle in e["placeholder"].casefold() or (e["kind"] == "text" and needle in e["prints"].casefold())
        ]
        answer["matches"] = paths[:limit]
        if len(paths) > limit:
            answer["note"] = f"{len(paths)} paths match; the first {limit} are listed — narrow the query."
        if not paths:
            answer["note"] = "Nothing in this report is called that, and no path contains it."
    return answer


__all__ = ["DEFAULT_LIMIT", "MAX_LIMIT", "catalogue", "find", "line", "owners"]
