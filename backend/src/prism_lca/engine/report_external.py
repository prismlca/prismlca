"""A chapter written or changed from outside the app: the store path of an external agent.

The app's own writer stores a chapter through the gate, with a second model reading it. An agent
connected from outside brings its own model and nobody reads behind it, so its text is judged by the
one thing no reading can make right — the **contract** between the placeholders and the data
(`report_review.CONTRACT_FINDINGS`) — and stored as what it is: somebody else's text, unread, for the
author to release. Everything the gate would say about wording goes back to the agent as hints.

What holds after every stored edit:

* The contract holds — every placeholder resolves, every reference points at something printed, units
  fit, and no number stands typed without somebody having decided about it. That is validity, not
  truth: nothing here knows whether the agent linked the *right* member.
* A sentence the edit did not touch prints what it printed before. The agent reads and writes the
  chapter in today's positions (`report_rebase`), and the stored text is bound by position.
* No warning disappears. Every finding the staleness check had open under the chapter stays open
  (`report_staleness.keep_stale`); a chapter that needs an update is not edited at all.
* The chapter is the client's: `source` "ai", `client` set, accepted under "contract, unread"
  (`report_record`), and the author's release — which names a wording — no longer holds.
* The wording it replaced is the first of the chapter's earlier wordings (`report_revisions`), and
  `revert` puts it back while the chapter still carries the client's edit.

A typed number is never bound for the agent the way the internal gate binds one for its writer: the
gate matches a value and a unit, and with no reader behind it nobody would notice a wrong match. The
agent gets the candidates and decides — or says outright that no placeholder exists, and the number
becomes an open point for the author.
"""
from __future__ import annotations

from collections import Counter
from typing import Any

from pydantic import BaseModel

from prism_lca.engine import (
    gate_journal,
    report_audit,
    report_data,
    report_gate,
    report_pipeline,
    report_prompts,
    report_reading,
    report_rebase,
    report_record,
    report_release,
    report_review,
    report_revisions,
    report_sentences,
    report_staleness,
    report_typed_numbers,
)
from prism_lca.engine.report_pipeline import significance
from prism_lca.engine.report_store import ReportStore, text_version
from prism_lca.errors import PrismError


class Replacement(BaseModel):
    #: Text as it stands in the chapter's source (today's positions), found exactly once.
    old: str
    #: What takes its place; empty removes it.
    new: str = ""


class ExternalEdit(BaseModel):
    #: Exact replacements in the chapter's source — the normal form of a change.
    replacements: list[Replacement] | None = None
    #: The whole new text — the only form for a chapter that has none, and allowed for any.
    text: str | None = None
    #: The wording and the numbers the agent read (`report_read`): both must still be the stored ones.
    text_version: str | None = None
    snapshot_id: str | None = None
    #: Judge only, store nothing.
    check_only: bool = False
    #: The agent's statement that the typed numbers it leaves have no placeholder: each becomes an
    #: open point for the author instead of a refusal.
    unlinked_numbers: bool = False
    #: Whether the edit changes what the chapter claims — then the chapters summing it up are told
    #: to check their wording; a change of form leaves them alone.
    changes_claims: bool = False


def _refused(message: str, hint: str = "", code: str = "report_edit_refused") -> PrismError:
    return PrismError(message, code=code, status_code=409, hint=hint or None)


def _replaced(text: str, replacements: list[Replacement]) -> str:
    """`text` with each replacement carried out, in order — each `old` has to stand exactly once."""
    for n, change in enumerate(replacements, start=1):
        count = text.count(change.old) if change.old else 0
        if count != 1:
            where = "is not in the chapter's text" if count == 0 else f"stands {count} times in the chapter's text"
            raise _refused(
                f"Replacement {n}: `old` {where}, so nothing was changed.",
                "Copy `old` from the chapter's `text` as report_read returned it (the source with its "
                "placeholders, not the printed text), long enough to be unique.",
                "report_edit_not_found",
            )
        text = text.replace(change.old, change.new, 1)
    return text


#: What an agent does about a finding that refuses its edit, in the terms of its own tools. The
#: finding's own sentence is written for the app's writer, whose brief lists the references and whose
#: typed numbers are repaired for it; an agent looks things up with `report_read` and decides itself.
_FIND = 'look it up with report_read action="find" (a name or a printed figure; catalogue=true lists every placeholder)'
_REMEDIES = {
    "unresolved_placeholder": f"Write a path that exists: {_FIND}.",
    "malformed_placeholder": f"Write the placeholder in one of the forms the report knows: {_FIND}.",
    "unknown_reference": (
        "Use a label the report prints: the `ref` values under `renders` in report_read, of this chapter "
        "or of another. Or drop the reference."
    ),
    "unit_mismatch": (
        "The words beside the placeholder name another unit than it prints. Take the placeholder whose "
        "unit your sentence means, or change the words."
    ),
    "duplicated_unit": "A `_text` placeholder prints its own unit or % sign: remove the one you typed after it.",
    "empty_chapter": 'Send a text; to take your own edit back use action="revert".',
    "emoji": "Remove the emoji.",
}
_TYPED_WITH_CANDIDATES = (
    "Write the placeholder under `candidates` that means what your sentence says (`of` names whose value "
    "each is). If none of them means it, the figure is not that value: do not take the nearest one."
)
_TYPED_ALONE = (
    "No placeholder prints this figure today. If it is computed from values of the report, write the "
    "derivation — {{sum(a, b)}}, {{diff(a, b)}}, {{percent(a, b)}}, {{change(a, b)}}, {{factor(a, b)}} — "
    'with paths from report_read action="find". Only if it is not a result of this report at all (a '
    "literature value, a figure the user gave you): send the edit again with unlinked_numbers=true, and "
    "the number is left for the author to check."
)


def _shown(finding: dict[str, Any], *, refusing: bool = False) -> dict[str, Any]:
    """A finding as the agent gets it: what it is, what the check says, the candidates — and, where it
    refuses the edit, what the agent does about it with the tools it has."""
    kind = str(finding.get("kind") or "")
    out: dict[str, Any] = {"kind": kind}
    said = str(finding.get("detail") or finding.get("message") or "").strip()
    if said:
        out["what"] = said
    if finding.get("names"):
        out["names"] = [str(n) for n in finding["names"]][:6]
    candidates = [c for c in finding.get("candidates") or [] if isinstance(c, dict)]
    if candidates:
        out["candidates"] = [
            {
                "placeholder": "{{" + str(c.get("path")) + "}}",
                "prints": str(c.get("prints")),
                **({"of": str(c["label"])} if c.get("label") else {}),
            }
            for c in candidates[:3]
        ]
    if refusing:
        if kind == "literal_number" and len(candidates) > 1:
            # The check's sentence names the first candidate as the one to write, which is right for
            # the app's own repair and wrong for an agent that has to choose by meaning.
            out["what"] = f"The figure {out.get('names', ['?'])[0]} is typed out; {len(candidates)} placeholders print it today."
        do = (_TYPED_WITH_CANDIDATES if candidates else _TYPED_ALONE) if kind == "literal_number" else _REMEDIES.get(kind)
        if do:
            out["do"] = do
    return out


def _new_numbers(typed: list[dict[str, Any]], section: dict[str, Any]) -> list[dict[str, Any]]:
    """The typed numbers this edit brings in — beyond the ones the chapter already carries a point for.

    Those are the author's to decide and not the agent's to answer for again. Counted per number
    rather than matched by sentence: an edit elsewhere in the sentence moves a kept number's place
    without making it a new one, while one more "42" than the chapter had is one the edit typed.
    """
    kept = Counter(str(p.get("number")) for p in report_typed_numbers.typed(report_review.current_review(section)))
    new: list[dict[str, Any]] = []
    for finding in typed:
        number = str((finding.get("names") or [""])[0])
        if kept[number] > 0:
            kept[number] -= 1
        else:
            new.append(finding)
    return new


def _kept_open(
    fresh: dict[str, Any], section: dict[str, Any], open_findings: list[dict[str, Any]], data: dict[str, Any]
) -> dict[str, Any]:
    """The freshness record of the edited text, with every finding that was open still open.

    The record files what a sentence said about a member under the path the sentence cites, and the
    edited text cites today's positions. So the stored record's entries and the open findings are
    restated in those positions first — a rank that moved under "hotspots.0" is, in the text as it
    is stored now, a rank that moved under the path its member has today — and then kept
    (`report_staleness.keep_stale`).
    """
    stored = section.get("based_on")
    if not isinstance(stored, dict) or not open_findings:
        return fresh
    pins = section.get("bindings") or {}
    restated = report_rebase.rebase_record(stored, data, pins)
    findings = [
        {**f, "path": report_rebase.rebase_key(str(f["path"]), data, pins) or f["path"]}
        if f.get("kind") in ("bands", "ranks") and f.get("path")
        else f
        for f in open_findings
    ]
    kept = report_staleness.keep_stale(fresh, restated, findings)
    if any(f.get("kind") == "comparison" for f in open_findings):
        # No record carries a comparison finding; this keeps the question asked after the edit.
        kept = {**kept, report_staleness.COMPARE_AFRESH: True}
    return kept


def _changed_sentences(before: str, after: str) -> list[str]:
    """The printed sentences the edit made or changed, in reading order."""
    had = set(report_sentences.sentences(before))
    return [s for s in report_sentences.sentences(after) if s.strip() and s not in had]


def edit(
    audit: Any,
    database: str,
    report: dict[str, Any],
    data: dict[str, Any],
    section_id: str,
    body: ExternalEdit,
    client: str,
) -> dict[str, Any]:
    """Judge an external change to one chapter and store it when the contract holds.

    `report` and `data` are one snapshot (`report_pipeline.analysis_snapshot`). Returns
    `{stored, …}`: on a store the new `text_version`, the printed sentences that changed and the
    hints; on a refusal `refused` (the contract findings, each with its remedy) beside the hints.
    Raises `PrismError` where the chapter may not be changed at all.
    """
    report_id = str(report.get("id"))
    section = next((s for s in report.get("sections") or [] if s.get("id") == section_id), None)
    if section is None:
        raise PrismError(f"No section '{section_id}'.", code="report_section_not_found", status_code=404)
    name = report_audit.chapter_label(section)
    stored = str(section.get("text") or "")
    writing = not stored.strip()

    if not body.snapshot_id or body.text_version is None:
        raise _refused(
            "An edit names what it was made against: pass `text_version` and `snapshot_id` as report_read "
            "returned them for this chapter.",
            code="report_edit_unanchored",
        )
    # The numbers first: an edit against moved numbers would be bound to members its author never saw.
    report_pipeline.require_snapshot(database, report_id, report, body.snapshot_id)
    if text_version(stored) != body.text_version:
        raise PrismError(
            f"The chapter '{name}' changed after you read it — another write landed first. Nothing was "
            "changed.",
            code="report_text_moved",
            status_code=409,
            hint="Read the chapter again with report_read and redo the change against its current text.",
        )

    known = report_gate.known_method_families()
    open_findings, remedy = report_release.judged(section, report, data, known) if not writing else ([], "none")
    allowed, why = report_reading.may(section, report, remedy)
    if allowed == "nothing":
        raise _refused(f"The chapter '{name}' cannot be changed from outside: {why}.")

    today = report_rebase.rebase(stored, data, section.get("bindings") or {})
    if body.text is not None and body.replacements:
        raise _refused("Pass either `replacements` or `text`, not both.", code="report_edit_form")
    if body.text is not None:
        text = body.text
    elif body.replacements:
        if writing:
            raise _refused(
                f"The chapter '{name}' has no text yet, so there is nothing to replace in it.",
                "Pass the whole chapter as `text`.",
                "report_edit_form",
            )
        text = _replaced(today, body.replacements)
    else:
        raise _refused("Pass `replacements` (exact old/new pairs) or `text` (the whole chapter).", code="report_edit_form")
    if text == today:
        raise _refused("The change leaves the chapter's text as it is; nothing was stored.", code="report_edit_empty")

    # The evidence the chapter was accepted with stays evidence for the sentences an edit leaves alone.
    lookups = list(section.get("lookups") or []) if not writing and body.text is None else []
    judged_against = {**data, "looked_up": lookups} if lookups else data
    # By position: the text is in today's positions, so an untouched sentence's index names the member
    # its pin named, and a new sentence means the member standing there today.
    bindings = report_data.bindings_for(text, judged_against)
    lang = report.get("lang", "en")
    verdict = report_prompts.check_proposal(
        text, section, judged_against, lang, weak_percent=significance(report), report=report, bindings=bindings
    )
    findings = [f for f in verdict.get("findings") or [] if isinstance(f, dict)]
    contract = report_review.contract(findings)
    hints = report_review.hints(findings)

    # Typed numbers: one point each, as the internal path keeps them for the author. The ones the
    # chapter already carries a point for were decided, or are waiting, before this edit; the new ones
    # block unless the agent says no placeholder exists.
    typed = [f for f in contract if f.get("kind") == "literal_number"]
    points: list[dict[str, Any]] | None = []
    if typed:
        points = report_typed_numbers.points(
            typed,
            text,
            lambda sentence: report_review.printed(sentence, judged_against, lang, bindings),
            report_typed_numbers.typed(report_review.current_review(section)),
            body.snapshot_id,
        )
    new_numbers = _new_numbers(typed, section)
    blocking = [f for f in contract if f.get("kind") != "literal_number"]
    if new_numbers and not (body.unlinked_numbers and points is not None):
        blocking = [*blocking, *new_numbers]

    gate_journal.note(
        database=database,
        report_id=report_id,
        section_id=section_id,
        kind=str(section.get("kind") or "prose"),
        store=not body.check_only,
        ok=not blocking,
        findings=findings,
        # Only the contract blocked; every other kind was the client's to answer for.
        advisory_kinds=frozenset(str(f.get("kind")) for f in hints) | report_prompts.ADVISORY_FINDINGS,
        text_chars=len(text),
        lookups=len(lookups),
        model=None,
        run=None,
        attempt=None,
        client=client,
    )
    answer: dict[str, Any] = {"chapter": {"id": section_id, "title": name}}
    if hints:
        answer["hints"] = [_shown(f) for f in hints]
    if blocking:
        return {
            **answer,
            "stored": False,
            "error": (
                f"Not stored: {len(blocking)} thing{'s' if len(blocking) != 1 else ''} in the text break"
                f"{'' if len(blocking) != 1 else 's'} the link between the chapter and the report's data. "
                "Each entry under `refused` says `what` is wrong and what to `do`; the chapter is unchanged."
            ),
            "refused": [_shown(f, refusing=True) for f in blocking],
        }
    printed_before = report_review.printed(stored, data, lang, section.get("bindings") or {})
    printed_after = report_review.printed(text, judged_against, lang, bindings)
    answer["printed"] = _changed_sentences(printed_before, printed_after)
    if body.check_only:
        return {**answer, "stored": False, "would_store": True}

    fresh = report_staleness.with_sources(
        report_staleness.components(text, bindings, report, data), section, report, data, lookups
    )
    patch: dict[str, Any] = {
        # A legacy chapter's caption pins live in the bindings this write replaces: written out first,
        # or a caption would fall back to positions and print another member's figure.
        **report_staleness.caption_migration(section),
        "kind": section.get("kind", "prose"),
        "text": text,
        "expected_text_version": body.text_version,
        # Somebody else's text from now on, whatever it was: the client wrote or changed it.
        "source": "ai",
        "client": client,
        # With what it replaced, so that taking the edit back puts back that wording and no other:
        # the version of the text that stood, or "" for a chapter that had none.
        "changed": {**report_record.changed(report_record.CLIENT, client), "replaced": "" if writing else text_version(stored)},
        "accepted": report_record.accepted(report_record.CONTRACT_UNREAD, client, text),
        "bindings": bindings,
        # A first text is stamped against today. An edit keeps every finding that was open under the
        # chapter open: only the app's own update, or the author, answers one.
        "based_on": fresh if writing else _kept_open(fresh, section, open_findings, data),
        "lookups": lookups,
        "findings": hints,
        # The points of the wording that is stored: the typed numbers kept for the author, or none —
        # a reading of the earlier wording does not describe this one.
        "ai_review": (
            report_review.record({"issues": points}, None, text) if points else None
        ),
    }
    if writing:
        # One clock reading for the origin and the change: that is how a reader tells a chapter the
        # client wrote from one it edited.
        patch.update(model=None, generated_at=patch["changed"]["at"])
    if writing or body.changes_claims:
        # What the chapters summing this one up compare against: a first text and a changed claim
        # ask them to read again, a change of form does not.
        patch["written_sha"] = report_staleness.written_fingerprint({"text": text})
    # A second reader's open points describe the wording that goes: with the edit they leave the
    # chapter, as they do under an edit by hand, and stay with the earlier wording. The agent is told,
    # so that the author hears it from somebody.
    lapsed = [
        i
        for i in (report_review.current_review(section) or {}).get("issues") or []
        if i.get("status") == "open" and i.get("origin") != report_typed_numbers.ORIGIN
    ]
    ReportStore().update_section(database, report_id, section_id, patch)
    report_audit.note(
        audit,
        "write_report_chapter_external" if writing else "edit_report_chapter_external",
        f"{'Write' if writing else 'Edit'} chapter '{name}' in report '{report_audit.report_label(report)}' from "
        f"outside the app ({section.get('kind', 'prose')}, {report_audit.size(text)}"
        + (f", {len(points)} typed number(s) left to check" if points else "")
        + f", client '{client}')",
        database=database,
        source="ai",
    )
    return {
        **answer,
        "stored": True,
        "text_version": text_version(text),
        "release": "The author has to release this chapter in the app (Approve report); until then every export is a draft.",
        **({"numbers_left_for_the_author": len(points)} if points else {}),
        **(
            {
                "reader_points_lapsed": (
                    f"{len(lapsed)} open point{'s' if len(lapsed) != 1 else ''} of the app's second reader described the "
                    "wording before your edit and "
                    f"{'are' if len(lapsed) != 1 else 'is'} no longer shown with the chapter; the earlier wording keeps "
                    'them ("Earlier wording" in the chapter editor). Tell the user.'
                )
            }
            if lapsed
            else {}
        ),
        **(
            {"warnings_still_open": [str(f.get("message") or "") for f in open_findings if str(f.get("message") or "").strip()]}
            if open_findings
            else {}
        ),
    }


def revert(audit: Any, database: str, report_id: str, section_id: str, client: str) -> dict[str, Any]:
    """Put back the wording the client's own last edit replaced — while the chapter still carries it.

    An earlier wording stored again is recognised by the store and comes back with its own record:
    who wrote it, how it was accepted, its pins and its points (`report_revisions`).
    """
    store = ReportStore()
    report = store.get(database, report_id)
    section = next((s for s in report.get("sections") or [] if s.get("id") == section_id), None)
    if section is None:
        raise PrismError(f"No section '{section_id}'.", code="report_section_not_found", status_code=404)
    name = report_audit.chapter_label(section)
    maker = section.get("changed") or {}
    if maker.get("by") != report_record.CLIENT or maker.get("name") != client:
        raise _refused(
            f"The chapter '{name}' no longer carries an edit of yours — its present wording was made by "
            f"{'the author' if maker.get('by') == report_record.AUTHOR else 'somebody else'} — so there is "
            "nothing of yours to take back.",
            "Read the chapter again; a further change goes through an edit like any other.",
            "report_revert_not_yours",
        )
    stored = str(section.get("text") or "")
    replaced = maker.get("replaced")
    earlier = next(iter(report_revisions.listed(section)), None)
    if replaced == "":
        # The client wrote this chapter from empty: taking that back leaves it empty and nobody's —
        # whatever older wordings the chapter still keeps from before it was emptied.
        patch: dict[str, Any] = {
            "text": "", "source": None, "model": None, "client": None, "generated_at": None,
            "bindings": {}, "based_on": None, "lookups": [], "findings": [], "ai_review": None,
        }
    elif (
        earlier is not None
        and replaced == text_version(str(earlier["text"]))
        and (judged_by := report_revisions.judged_by(earlier)) is not None
    ):
        # The wording comes back as it stood: its pins and record from the store, and the freshness
        # record it was judged by — not a new one against today, which would close what was open.
        text = str(earlier["text"])
        patch = {
            **report_staleness.caption_migration(section),
            "text": text,
            "bindings": earlier.get("bindings") or {},
            **{key: judged_by.get(key) for key in report_revisions.JUDGED_BY},
        }
    else:
        raise _refused(
            f"The wording your edit of '{name}' replaced is not the chapter's latest earlier wording any "
            "more, so it cannot be put back from here.",
            "Tell the user: the earlier wordings are in the chapter editor under \"Earlier wording\".",
            "report_revert_gone",
        )
    store.update_section(
        database, report_id, section_id, {**patch, "kind": section.get("kind", "prose"), "expected_text_version": text_version(stored)}
    )
    report_audit.note(
        audit,
        "revert_report_chapter_external",
        f"Take back the external edit of chapter '{name}' in report '{report_audit.report_label(report)}' "
        f"(client '{client}')",
        database=database,
        source="ai",
    )
    after = next(s for s in store.get(database, report_id)["sections"] if s.get("id") == section_id)
    return {
        "chapter": {"id": section_id, "title": name},
        "reverted": True,
        "text_version": text_version(after.get("text")),
        "state": "empty" if not str(after.get("text") or "").strip() else "written",
    }


__all__ = ["ExternalEdit", "Replacement", "edit", "revert"]
