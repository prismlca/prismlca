"""A report's outline changed by an agent outside the app: chapters added, renamed, moved and taken
out, and the abbreviation list filled.

The outline is the author's, and an agent gets the part of it a writer needs: a chapter of a kind the
report lacks, any number of free written chapters with a title of their own, another heading, another
place — and the explanations of the abbreviations the document uses. What it may not do is decided
here, in sentences the agent can act on:

* one chapter of each standard kind; only free written chapters repeat;
* the summary and the abbreviations are front matter and stay in front, as in the app's chapter list;
* a locked chapter is neither renamed nor taken out;
* a chapter the agent added itself goes again without a question while it has no text (`remove`).
  Every other removal is `delete`: reports keep no undo, so the app asks the author first — that
  question is the caller's to put (the app's MCP server), and the two are separate operations so
  that it can tell which one needs it before the chapter is touched.

Chapter settings, figures, captions, additional instructions and the report's own settings are not
here at all. Every change is an audit line under the client's name.
"""
from __future__ import annotations

import re
from typing import Any

from prism_lca.engine import (
    report_abbreviations,
    report_addressing,
    report_audit,
    report_kinds,
    report_reading,
    report_record,
    report_revisions,
)
from prism_lca.engine.report_i18n import chapter_name, kind_title, normalise
from prism_lca.engine.report_store import ReportStore, text_version
from prism_lca.errors import PrismError

#: Front matter: the renderer prints these before the chapters whatever the stored order says, and the
#: app's chapter list will not move them.
PINNED = ("summary", "abbreviations")
FREE = "prose"

#: A heading is one line of the document.
MAX_TITLE = 160

_REF = re.compile(r"\{\{\s*ref:([^}\s]+)\s*\}\}")


def _refused(message: str, hint: str = "", code: str = "report_outline_refused") -> PrismError:
    return PrismError(message, code=code, status_code=409, hint=hint or None)


def _ordered(report: dict[str, Any]) -> list[dict[str, Any]]:
    return sorted(report.get("sections") or [], key=lambda s: s.get("order", 0))


def _named(report: dict[str, Any], named: str) -> dict[str, Any]:
    return report_addressing.chapters(report, [named])[0]


def _name(section: dict[str, Any], report: dict[str, Any]) -> str:
    """The heading the document prints for this chapter."""
    return chapter_name(section, normalise(report.get("lang")))


def _has_text(section: dict[str, Any]) -> bool:
    return bool(str(section.get("text") or "").strip())


def _title(raw: str | None) -> str:
    title = " ".join(str(raw or "").split())
    if len(title) > MAX_TITLE:
        raise _refused(
            f"A chapter title is one heading line; this one has {len(title)} characters (at most {MAX_TITLE}).",
            code="report_outline_title",
        )
    return title


def _untitled_free(report: dict[str, Any], but: dict[str, Any] | None = None) -> dict[str, Any] | None:
    return next(
        (
            s
            for s in _ordered(report)
            if s.get("kind", FREE) == FREE and not str(s.get("title") or "").strip() and s is not but
        ),
        None,
    )


def _in_order(report: dict[str, Any]) -> list[dict[str, str]]:
    """The chapters as the document prints them: the front matter first, then the stored order."""
    sections = _ordered(report)
    front = [s for kind in PINNED for s in sections if s.get("kind") == kind]
    rest = [s for s in sections if s.get("kind") not in PINNED]
    return [{"id": str(s.get("id")), "title": _name(s, report)} for s in [*front, *rest]]


def _where(report: dict[str, Any], section_id: str) -> str:
    order = _in_order(report)
    at = next(i for i, c in enumerate(order) if c["id"] == section_id)
    return "first in the document" if at == 0 else f"after “{order[at - 1]['title']}”"


def _what_next(section: dict[str, Any], report: dict[str, Any]) -> str:
    kind = str(section.get("kind") or FREE)
    if kind == "abbreviations":
        return (
            'It prints the report\'s abbreviation list: read what the document uses with action="abbreviations" '
            'and store the explanations with action="explain_abbreviations".'
        )
    if kind in report_reading.GENERATED_FROM:
        return f"It has no text to write: it is generated from {report_reading.GENERATED_FROM[kind]}."
    allowed, why = report_reading.may(section, report)
    if allowed == "nothing":
        return f"It cannot be written yet: {why}."
    return (
        "It is empty. Read it with report_read (its `brief` says what it is for, `renders` what it prints), "
        "then write it with report_edit, passing the whole chapter as `text`."
    )


def add(
    audit: Any, database: str, report_id: str, kind: str, title: str | None, after: str | None, client: str
) -> dict[str, Any]:
    """Add a chapter: one of a kind the report lacks, or a free written chapter with its own title."""
    store = ReportStore()
    report = store.get(database, report_id)
    sections = _ordered(report)
    kind = str(kind or "").strip()
    missing = [k.kind for k in report_kinds.KINDS if k.kind not in {s.get("kind") for s in sections}]
    if kind not in report_kinds.BY_KIND:
        raise _refused(
            f"There is no chapter kind '{kind}'.",
            f"Kinds: {', '.join(k.kind for k in report_kinds.KINDS)}. This report lacks: {', '.join(missing) or 'none'}.",
            "report_bad_kind",
        )
    title = _title(title)
    if kind == FREE:
        untitled = _untitled_free(report)
        if not title and untitled is not None:
            raise _refused(
                f"A free written chapter needs a title of its own: this report already has an untitled one, "
                f"printed as “{_name(untitled, report)}”.",
                "Pass `title`.",
                "report_outline_title",
            )
    else:
        twin = next((s for s in sections if s.get("kind") == kind), None)
        if twin is not None:
            raise _refused(
                f"This report already has a chapter of kind '{kind}': “{_name(twin, report)}” ({twin.get('id')}). "
                "A report carries one chapter of each kind; only free written chapters (kind 'prose') repeat.",
                "Work on the chapter that is there, or add a 'prose' chapter with a title of its own."
                + (f" Kinds this report lacks: {', '.join(missing)}." if missing else ""),
                "report_outline_kind_present",
            )
    at: int | None = None
    note = ""
    if after and str(after).strip():
        if kind in PINNED:
            note = f"The {kind_title(kind, 'en').lower()} is front matter and is printed in front; `after` was not used."
        else:
            anchor = _named(report, str(after))
            at = sections.index(anchor) + 1
            if anchor.get("kind") in PINNED:
                # Behind the front matter as a whole, wherever an older report stores its two chapters.
                at = max(at, max(i for i, s in enumerate(sections) if s.get("kind") in PINNED) + 1)
    spec = {"kind": kind, **({"title": title} if title else {})}
    section = store.add_section(
        database, report_id, spec, at=at, added=report_record.changed(report_record.CLIENT, client)
    )
    after_add = store.get(database, report_id)
    report_audit.note(
        audit,
        "add_report_chapter_external",
        f"Add chapter '{chapter_name(section)}' ({kind}) to report '{report_audit.report_label(report)}' from "
        f"outside the app (client '{client}')",
        database=database,
        source="ai",
    )
    return {
        "added": True,
        "chapter": report_reading.chapter_head(section, after_add),
        "placed": _where(after_add, str(section["id"])),
        "next": _what_next(section, after_add),
        **({"note": note} if note else {}),
    }


def rename(audit: Any, database: str, report_id: str, named: str, title: str | None, client: str) -> dict[str, Any]:
    """Give a chapter another heading; an empty title brings back the standard heading of its kind."""
    store = ReportStore()
    report = store.get(database, report_id)
    section = _named(report, named)
    was = _name(section, report)
    if section.get("locked"):
        raise _refused(
            f"The chapter “{was}” is locked by the author; a locked chapter is not renamed.",
            "Tell the user: only they can unlock it, in the app.",
        )
    title = _title(title)
    if title == str(section.get("title") or "").strip():
        raise _refused(
            f"The chapter is already called “{was}”." if title else f"The chapter “{was}” already carries the standard heading.",
            code="report_outline_unchanged",
        )
    if not title and section.get("kind", FREE) == FREE and _untitled_free(report, but=section) is not None:
        raise _refused(
            "Another free written chapter of this report is untitled already; two of them would print the same heading.",
            "Give this one a title.",
            "report_outline_title",
        )
    updated = store.update_section(database, report_id, str(section["id"]), {"title": title})
    after = store.get(database, report_id)
    now = _name(updated, after)
    report_audit.note(
        audit,
        "rename_report_chapter_external",
        f"Rename chapter '{was}' to '{now}' in report '{report_audit.report_label(report)}' from outside the app "
        f"(client '{client}')",
        database=database,
        source="ai",
    )
    # A sentence elsewhere that calls the chapter by its old name is prose, not a reference: nothing
    # follows a rename there, and the agent that renamed is the one who can say so.
    mentions = [
        {"id": str(s.get("id")), "title": _name(s, after)}
        for s in _ordered(after)
        if s.get("id") != section.get("id") and len(was) >= 4 and was.casefold() in str(s.get("text") or "").casefold()
    ]
    return {
        "renamed": True,
        "chapter": {"id": section.get("id"), "title": now},
        "was": was,
        "unchanged": "The chapter's text, its placeholders and the author's approval of it are as they were; "
        "references to its tables and figures still point at them.",
        **(
            {
                "mentioned_by_old_name": mentions,
                "note": f"These chapters name “{was}” in their text. A rename does not rewrite sentences: "
                "read them and correct the name with report_edit where it is meant as this chapter's heading.",
            }
            if mentions
            else {}
        ),
    }


def move(
    audit: Any, database: str, report_id: str, named: str, after: str | None, before: str | None, client: str
) -> dict[str, Any]:
    """Put a chapter after or before another one. The front matter keeps its place."""
    store = ReportStore()
    report = store.get(database, report_id)
    section = _named(report, named)
    name = _name(section, report)
    front_matter = "The summary and the abbreviation list are front matter: they are printed in front, whatever the order of the chapters."
    if section.get("kind") in PINNED:
        raise _refused(f"The chapter “{name}” cannot be moved. {front_matter}", code="report_outline_pinned")
    after, before = str(after or "").strip(), str(before or "").strip()
    if bool(after) == bool(before):
        raise _refused(
            "Say where the chapter goes: pass `after` or `before` with the chapter it is to stand next to — one of the two.",
            code="report_outline_place",
        )
    anchor = _named(report, after or before)
    if anchor is section:
        raise _refused("A chapter cannot be placed next to itself.", code="report_outline_place")
    if before and anchor.get("kind") in PINNED:
        raise _refused(f"Nothing is placed before “{_name(anchor, report)}”. {front_matter}", code="report_outline_pinned")
    sections = _ordered(report)
    front = [s for kind in PINNED for s in sections if s.get("kind") == kind]
    rest = [s for s in sections if s.get("kind") not in PINNED and s is not section]
    at = 0 if anchor.get("kind") in PINNED else rest.index(anchor) + (1 if after else 0)
    rest.insert(at, section)
    order = [str(s["id"]) for s in [*front, *rest]]
    if order == [str(s["id"]) for s in sections]:
        raise _refused(f"The chapter “{name}” already stands there.", code="report_outline_unchanged")
    store.reorder_sections(database, report_id, order)
    moved = store.get(database, report_id)
    report_audit.note(
        audit,
        "move_report_chapter_external",
        f"Move chapter '{name}' {_where(moved, str(section['id']))} in report "
        f"'{report_audit.report_label(report)}' from outside the app (client '{client}')",
        database=database,
        source="ai",
    )
    return {
        "moved": True,
        "chapter": {"id": section.get("id"), "title": name},
        "placed": _where(moved, str(section["id"])),
        "order": _in_order(moved),
        "unchanged": "Chapter numbers and references follow the new order by themselves; no text changed.",
    }


def _added_by(section: dict[str, Any]) -> str | None:
    added = section.get("added")
    if isinstance(added, dict) and added.get("by") == report_record.CLIENT and added.get("name"):
        return str(added["name"])
    return None


def _kept_wordings(section: dict[str, Any], but_by: str | None = None) -> int:
    """How many earlier wordings the chapter keeps — without those `but_by` made itself, if named.

    They are what "Earlier wording" in the chapter editor puts back, and they go with the chapter: an
    empty chapter that keeps somebody's wording is not empty in the sense that nothing is lost.
    """
    def own(entry: dict[str, Any]) -> bool:
        maker = entry.get("by") if isinstance(entry.get("by"), dict) else {}
        return but_by is not None and maker.get("by") == report_record.CLIENT and maker.get("name") == but_by

    return sum(1 for entry in report_revisions.listed(section) if not own(entry))


def _left_pointing(report: dict[str, Any], section: dict[str, Any], data: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The chapters whose text points at a table or figure that only this chapter prints.

    Read off the report's numbers where they are in memory (`data`): which labels a chapter offers
    depends on them. Without them only the chapter's own figures are known — their labels carry its id.
    """
    sid = str(section.get("id"))
    others = [s for s in _ordered(report) if s.get("id") != sid]
    if data is not None:
        before = set(report_reading.reference_targets(report, data))
        gone = before - set(report_reading.reference_targets({**report, "sections": others}, data))
    else:
        gone = None
    out = []
    for other in others:
        refs = sorted(
            {
                ref
                for ref in _REF.findall(str(other.get("text") or ""))
                if (ref in gone if gone is not None else f"section-{sid}" in ref)
            }
        )
        if refs:
            out.append({"id": str(other.get("id")), "title": _name(other, report), "references": refs})
    return out


def take_out(
    audit: Any,
    database: str,
    report_id: str,
    named: str,
    client: str,
    *,
    own: bool,
    data: dict[str, Any] | None = None,
    asked_about: str | None = None,
) -> dict[str, Any]:
    """Take a chapter out of the report.

    `own=True` is the agent's `remove`: only a chapter this client added, and only while it has no
    text. `own=False` is `delete`, for any chapter that is not locked — the caller has asked the
    author, and `asked_about` is the version of the text the question named: a chapter whose text
    has changed since is kept, because nobody agreed to lose that text. The conditions are judged
    again on the stored chapter at the moment it goes.
    """
    store = ReportStore()
    report = store.get(database, report_id)
    section = _named(report, named)
    name = _name(section, report)

    def keep(stored: dict[str, Any]) -> None:
        if stored.get("locked"):
            raise _refused(
                f"The chapter “{name}” is locked by the author; a locked chapter is not taken out.",
                "Tell the user: only they can unlock it, in the app.",
            )
        if asked_about is not None and text_version(stored.get("text")) != asked_about:
            raise PrismError(
                f"The text of the chapter “{name}” changed while its removal was being decided, so it was kept.",
                code="report_text_moved",
                status_code=409,
                hint="Look at the chapter again (report_read) before you decide whether it is still to go.",
            )
        if not own:
            return
        if _has_text(stored):
            raise _refused(
                f"The chapter “{name}” has text, so it is not removed without the author: reports keep no undo.",
                'If it is to go with its text, use action="delete" — the author is asked in the PrismLCA window.',
                "report_outline_not_empty",
            )
        if _added_by(stored) != client:
            raise _refused(
                f"The chapter “{name}” was not added by you, so it is not yours to remove.",
                'If the user wants it gone, use action="delete" — the author is asked in the PrismLCA window.',
                "report_outline_not_yours",
            )
        if _kept_wordings(stored, but_by=client):
            raise _refused(
                f"The chapter “{name}” is empty now, but it keeps an earlier wording somebody else wrote, which "
                "the author can still put back — so it is not removed without the author.",
                'If it is to go, use action="delete" — the author is asked in the PrismLCA window.',
                "report_outline_not_empty",
            )

    keep(section)
    pointing = _left_pointing(report, section, data)
    text = str(section.get("text") or "")
    earlier = _kept_wordings(section)
    store.delete_section(database, report_id, str(section["id"]), check=keep)
    report_audit.note(
        audit,
        "remove_report_chapter_external" if own else "delete_report_chapter_external",
        f"{'Remove the empty' if own else 'Delete'} chapter '{chapter_name(section)}' from report "
        f"'{report_audit.report_label(report)}' from outside the app ("
        + (
            report_audit.size(text) + (f", written with '{section['model']}'" if section.get("model") else "")
            if text.strip()
            else "no text"
        )
        + (f", {earlier} earlier wording(s)" if earlier else "")
        + f", client '{client}')",
        database=database,
        source="ai",
    )
    after = store.get(database, report_id)
    answer: dict[str, Any] = {
        "removed" if own else "deleted": True,
        "chapter": {"id": section.get("id"), "kind": section.get("kind"), "title": name},
        "text_lost": f"{len(text)} characters" if text.strip() else "none",
        **({"earlier_wordings_lost": earlier} if earlier else {}),
        "order": _in_order(after),
    }
    if pointing:
        answer["left_pointing"] = pointing
        answer["note"] = (
            "These chapters point at a table or figure that went with the chapter; each such sentence now "
            "prints a gap. Read them and correct the sentence with report_edit."
        )
    summing = [
        _name(s, after)
        for s in _ordered(after)
        if report_kinds.BY_KIND.get(str(s.get("kind")), report_kinds.BY_KIND[FREE]).summarising and _has_text(s)
    ]
    if text.strip() and summing and report_kinds.BY_KIND.get(str(section.get("kind")), report_kinds.BY_KIND[FREE]).worth_reading:
        answer["sums_up"] = (
            f"{' and '.join(f'“{n}”' for n in summing)} sum{'s' if len(summing) == 1 else ''} up the other "
            "chapters and may still say what the deleted one said. The app asks the author to check their "
            "wording; read them and correct what no longer holds with report_edit, and say so to the user."
        )
    return answer


def describe(report: dict[str, Any], named: str) -> dict[str, Any]:
    """What a `delete` would take, for the question the app puts to the author before it."""
    section = _named(report, named)
    text = str(section.get("text") or "")
    return {
        "report": {"id": report.get("id"), "name": str(report.get("name") or "")},
        "chapter": {"id": section.get("id"), "kind": section.get("kind"), "title": _name(section, report)},
        "characters": len(text) if text.strip() else 0,
        "text_version": text_version(section.get("text")),
        **({"earlier_wordings": _kept_wordings(section)} if _kept_wordings(section) else {}),
        **({"locked": True} if section.get("locked") else {}),
        **({"added_by": _added_by(section)} if _added_by(section) else {}),
    }


def _glossary(report: dict[str, Any]) -> dict[str, Any] | None:
    return next((s for s in _ordered(report) if s.get("kind") == "abbreviations"), None)


def abbreviations(report: dict[str, Any], document: str, units: list[str]) -> dict[str, Any]:
    """The abbreviations the document uses, each with where it stands and what the list says it means."""
    candidates = report_abbreviations.abbreviation_candidates(document, extra=units)
    contexts = report_abbreviations.abbreviation_contexts(document, candidates)
    resolved = report.get("abbreviations") or {}
    answer: dict[str, Any] = {
        "language": normalise(report.get("lang")),
        "abbreviations": [
            {
                "abbreviation": c,
                **({"explained_as": resolved[c]} if resolved.get(c) else {}),
                **({"stands_in": contexts[c]} if contexts.get(c) else {}),
            }
            for c in candidates
        ],
        "unexplained": [c for c in candidates if not resolved.get(c)],
    }
    if _glossary(report) is None:
        answer["note"] = (
            "This report has no abbreviations chapter, so the list is not printed. "
            'Add it with action="add" kind="abbreviations" before you fill the list.'
        )
    return answer


def explain(
    audit: Any,
    database: str,
    report: dict[str, Any],
    document: str,
    units: list[str],
    expansions: dict[str, str],
    client: str,
) -> dict[str, Any]:
    """Store explanations for abbreviations the document uses; the rest of the list stays as it is.

    An entry for something the document does not use is dropped, as on the app's own path — the list
    explains the document, and an agent cannot grow it past that.
    """
    glossary = _glossary(report)
    if glossary is None:
        raise _refused(
            "This report has no abbreviations chapter, so there is no list to fill.",
            'Add the chapter first: action="add" kind="abbreviations".',
            "report_outline_no_glossary",
        )
    if glossary.get("locked"):
        raise _refused("The abbreviations chapter is locked by the author; its list is not changed.")
    proposed = {str(k): str(v or "") for k, v in (expansions or {}).items()}
    if not any(v.strip() for v in proposed.values()):
        raise _refused(
            "Pass `expansions`: an object of abbreviation → what it stands for, in the report's language.",
            code="report_outline_form",
        )
    candidates = report_abbreviations.abbreviation_candidates(document, extra=units)
    before = dict(report.get("abbreviations") or {})
    accepted = report_abbreviations.accept_abbreviations(candidates, proposed)
    dropped = sorted(k for k in proposed if k.strip().lower() not in {a.lower() for a in accepted})
    why_dropped = (
        "not an abbreviation this document uses (or an empty explanation); the list explains the document "
        'only — action="abbreviations" lists what it uses'
    )
    if not accepted:
        return {
            "stored": False,
            "dropped": dropped,
            "why_dropped": why_dropped,
            "unexplained": [c for c in candidates if not before.get(c)],
        }
    # What the list already explains stays, as long as the document still uses it.
    merged = report_abbreviations.accept_abbreviations(candidates, {**before, **accepted})
    ReportStore().update(database, str(report["id"]), {"abbreviations": merged})
    report_audit.note(
        audit,
        "set_report_abbreviations_external",
        f"Explain {len(accepted)} abbreviation(s) in report '{report_audit.report_label(report)}' from outside "
        f"the app" + (f" ({len(dropped)} dropped as no candidate)" if dropped else "") + f" (client '{client}')",
        database=database,
        source="ai",
    )
    replaced = {k: before[k] for k in accepted if before.get(k) and before[k] != accepted[k]}
    return {
        "stored": True,
        "explained": accepted,
        **({"replaced": replaced} if replaced else {}),
        **({"dropped": dropped, "why_dropped": why_dropped} if dropped else {}),
        "unexplained": [c for c in candidates if not merged.get(c)],
    }


__all__ = ["PINNED", "abbreviations", "add", "describe", "explain", "move", "rename", "take_out"]
