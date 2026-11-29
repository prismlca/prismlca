"""One chapter cut to what one answer can carry — and the words that say what was left out.

A chapter of a large report is more than a tool result may hold: a results chapter over sixteen
indicators reads as 9,000 characters of text, as much again printed, eighty placeholders explained
and sixteen figures with their rows. A client that receives more than it accepts shortens the answer
itself, in the middle, without knowing what it cut. So a chapter that does not fit is answered in
its **parts**, each of which the reader can ask for by name:

* ``text`` — the source and what stands under it (freshness, open points, questions, the author's
  instructions). Always answered first: everything else explains it.
* ``printed`` — the same text as the page shows it.
* ``brief`` — what the chapter is for.
* ``links`` — one entry per placeholder.
* ``renders`` — the tables and figures.

A part that alone is larger than an answer is continued: a list (links, renders) from an index, a
text (source, printed) from a character offset at a paragraph break. Every cut is said in `left_out`,
with the call that returns the rest, so nothing is ever missing without a word about it.
"""
from __future__ import annotations

import json
from typing import Any

#: The parts of a chapter, in the order they are fitted, with the keys of the view each one holds.
#: The first key of a part is the one that is continued when the part alone is too large.
PARTS: dict[str, tuple[str, ...]] = {
    "text": ("text", "text_version", "freshness", "open_points", "questions", "author_instructions"),
    "printed": ("printed",),
    "brief": ("brief",),
    "links": ("links",),
    "renders": ("renders",),
}
_PART_KEYS = frozenset(key for keys in PARTS.values() for key in keys)

#: The least a continued text carries, so that a cut at "the last paragraph break that fits" cannot
#: come out as a handful of characters when the first paragraph is the long one.
_MIN_PIECE = 2_000


def size(value: Any) -> int:
    """Characters a value takes in the answer, as it is sent."""
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")))


def wanted_parts(parts: list[str] | None) -> list[str]:
    """The parts a caller asked for, in fitting order; all of them when none is named.

    Raises `KeyError` with a name that is no part.
    """
    if not parts:
        return list(PARTS)
    for name in parts:
        if name not in PARTS:
            raise KeyError(name)
    return [name for name in PARTS if name in parts]


def _piece(text: str, start: int, room: int) -> tuple[str, int]:
    """`text` from `start`, as much as `room` characters hold, ending at a paragraph or line break
    where one is in reach — and the offset the next piece starts at (the text's length at its end)."""
    end = len(text)
    if end - start <= room:
        return text[start:], end
    limit = start + max(room, _MIN_PIECE)
    if limit >= end:
        return text[start:], end
    # The widest break in reach: between two paragraphs, else two lines, else two words.
    for separator in ("\n\n", "\n", " "):
        at = text.rfind(separator, start + _MIN_PIECE // 2, limit)
        if at >= 0:
            cut = at + len(separator)
            return text[start:cut], cut
    return text[start:limit], limit


def portion(
    view: dict[str, Any], room: int, parts: list[str] | None = None, part_from: int = 0
) -> dict[str, Any]:
    """`view` with the parts that fit into `room` characters, and `left_out` for the rest.

    The chapter's head (id, kind, title, state, what may be done) is always there. The parts asked for
    are fitted in order; once one has to wait, the ones after it wait too. The first part is always
    begun, whatever its size — an answer has to hold something — and where it alone is larger than
    the room it is continued: `part_from` is where it starts in this answer (an index into links or
    renders, a character offset into the text), and it applies to the first part asked for.
    """
    names = wanted_parts(parts)
    out = {key: value for key, value in view.items() if key not in _PART_KEYS}
    chapter_id = view.get("id")
    spent = size(out)
    start = max(0, int(part_from or 0))
    waiting: list[str] = []
    resume: tuple[str, int, int] | None = None  # part, where it goes on, how much of it is left
    for position, name in enumerate(names):
        keys = [key for key in PARTS[name] if key in view]
        if not keys:
            continue
        if waiting or resume:
            waiting.append(name)
            continue
        first = position == 0
        offset = start if first else 0
        main = keys[0] if keys[0] == PARTS[name][0] else None
        rest = {key: view[key] for key in keys if key != main}
        whole = view.get(main) if main else None
        left = room - spent - size(rest)
        if isinstance(whole, list):
            shown: list[Any] = []
            for entry in whole[offset:]:
                cost = size(entry) + 1
                # At least one entry in a part that opens the answer, or a continuation never advances.
                if cost > left and (shown or not first):
                    break
                shown.append(entry)
                left -= cost
            remaining = len(whole) - offset - len(shown)
            if not shown and remaining:
                waiting.append(name)
                continue
            out[main] = shown
            if remaining:
                resume = (name, offset + len(shown), remaining)
        elif isinstance(whole, str):
            if not first and size(whole) > left:
                waiting.append(name)
                continue
            piece, end = _piece(whole, offset, max(left, 0))
            out[main] = piece
            if offset:
                out[f"{main}_from"] = offset
            if end < len(whole):
                resume = (name, end, len(whole) - end)
        elif main is not None:
            if not first and size({main: whole}) > left:
                waiting.append(name)
                continue
            out[main] = whole
        elif not first and size(rest) > room - spent:
            waiting.append(name)
            continue
        # What stands beside a part's main key belongs to its first piece only.
        if not offset:
            out.update(rest)
        spent = size(out)
    if waiting or resume:
        note: dict[str, Any] = {}
        calls: list[str] = []
        if resume:
            name, at, remaining = resume
            one, many = ("character", "characters") if isinstance(view.get(PARTS[name][0]), str) else ("entry", "entries")
            note["continues"] = {"part": name, "part_from": at, "left": f"{remaining} {one if remaining == 1 else many}"}
            calls.append(f'parts=["{name}"], part_from={at}')
        if waiting:
            note["parts"] = waiting
            calls += [f'parts=["{name}"]' for name in waiting]
        note["how"] = (
            "This chapter is larger than one answer. Read the rest with the same call, "
            f'chapters=["{chapter_id}"] and ' + " — then ".join(calls) + "."
        )
        out["left_out"] = note
    return out


__all__ = ["PARTS", "portion", "size", "wanted_parts"]
