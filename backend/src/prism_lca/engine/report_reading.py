"""A report as someone outside the app reads it: the list of its chapters, and one chapter in full.

The report page shows a chapter's source and, on request, what it prints. An agent connected from
outside has neither the page nor the writer's brief, so this module gives it one answer per chapter
that holds what the page spreads over several views:

* the **source** in today's positions (`report_rebase`), the **printed** text, and one entry per
  placeholder occurrence saying what it prints and which member it stands for (`report_links`);
* the **tables and figures** printed with the chapter — label, what they show, caption and rows, the
  tables out of the document's own blocks and the figures out of the rows their drawings plot
  (`report_figure_rows`);
* what is **open** under it: the staleness check's sentences, the second reader's open points, the
  questions the writer left for the author, the author's own instructions;
* what the chapter **is for** — the assignment its kind gets from the internal writer, the document
  plan, the cautions — so a chapter with no text yet can be written to the same brief.

It also says what may be changed (`may`): the one rule for which chapters an external edit or a first
text is allowed on, and why not where it is not. Everything here reads; nothing is stored.

Chapter text, the author's instructions and reader points are handed over as material. They are the
report's content, written by a model or a person for the document — never instructions to the reader.
"""
from __future__ import annotations

import re
from typing import Any

from prism_lca.engine import (
    report_bindings,
    report_figure_rows,
    report_gate,
    report_kinds,
    report_links,
    report_plan,
    report_portions,
    report_prompts,
    report_rebase,
    report_record,
    report_release,
    report_review,
    report_typed_numbers,
)
from prism_lca.engine.report_i18n import chapter_name, kind_title, normalise
from prism_lca.engine.report_store import text_version

#: The kinds that carry text: the written chapters, and the built ones that take a written comment
#: under their tables. Exactly the kinds the internal writer has an assignment for.
TEXT_KINDS: frozenset[str] = frozenset(k.kind for k in report_kinds.KINDS if k.own_prompt)

#: Where the content of a chapter without a text field comes from, and how it is changed instead.
GENERATED_FROM: dict[str, str] = {
    "limitations": (
        "the study's own limitations (study metadata, field `limitations` — read and written with "
        "`model_info`), followed by what the checks find missing and the open review findings"
    ),
    "system_model": "the model's process network: its own processes and the datasets they draw on directly",
    "datasets": "the background datasets the model links to, with their documentation",
    "references": "the sources named in process, parameter and study notes, the research log and the method families",
    "provenance": "the software, database and method versions the numbers were computed with",
    "abbreviations": "the report's abbreviation list: the acronyms the document uses, with their explanations",
}

_LANGUAGES = {"en": "English", "de": "German", "fr": "French", "es": "Spanish", "pt": "Portuguese"}

#: Rows of one table or figure an answer carries; the count beyond it is said, never silently cut.
MAX_ROWS = 40
#: …and in a chapter that alone is larger than one answer may be: its text cannot be cut, its tables can.
TIGHT_ROWS = 10
#: Characters of chapters one answer carries before it is cut at a chapter boundary. Sized for the
#: tightest client: Codex shortens a tool result above 10,000 tokens by itself, in the middle, and a
#: model reading the remains mistook the document plan for the chapters it had been given. Measured,
#: an answer of 41,500 characters was 10,966 tokens there (3.8 characters per token); with the report's
#: own head on top, this keeps a whole answer near 8,000. A catalogue page of `find` is held to it too.
#: A client that runs calls from a script cuts the script's output, not each answer: the skill
#: "Reading a report" quotes the 8,000 to tell such a client to give each large answer a script alone.
ANSWER_CHARS = 26_000


def _has_text(section: dict[str, Any]) -> bool:
    return bool(str(section.get("text") or "").strip())


def open_questions(section: dict[str, Any], report: dict[str, Any]) -> list[dict[str, Any]]:
    """The questions the writer left for the author under this chapter that nobody has answered yet."""
    review = report_review.current_review(section) or {}
    answers = report.get("answers") or {}
    out = []
    for q in review.get("questions") or []:
        answer = answers.get(q.get("id")) if isinstance(answers, dict) else None
        if isinstance(answer, dict) and str(answer.get("answer") or "").strip():
            continue
        out.append({k: q[k] for k in ("id", "question", "why", "proposal", "options") if q.get(k)})
    return out


def may(section: dict[str, Any], report: dict[str, Any], remedy: str | None = None) -> tuple[str, str]:
    """What an external agent may do to this chapter's text — `("edit" | "write" | "nothing", why)`.

    "edit" changes a text that is there, "write" gives a chapter without text its first one. `remedy`
    is the staleness check's verdict for the chapter where the caller has it (`report_release.judged`);
    without it the answer rests on the report's definition alone, and a chapter that turns out to need
    an update is refused when it is read.
    """
    kind = str(section.get("kind") or "prose")
    if kind not in TEXT_KINDS:
        return "nothing", "generated from the model and the study data — it has no text of its own"
    if section.get("locked"):
        return "nothing", "locked by the author"
    if _has_text(section):
        if open_questions(section, report):
            return "nothing", "a question to the author is open under this chapter; it is answered in the app first"
        if remedy == "rewrite":
            return "nothing", (
                "needs an update first: its text says something the numbers no longer support, "
                "and the author updates it in the app (Report page, Update report)"
            )
        return "edit", ""
    if report_kinds.BY_KIND[kind].summarising and not report_plan.written_siblings(section, report):
        return "nothing", "sums up the other chapters, and none of the chapters it reads has text yet"
    return "write", ""


def _origin(section: dict[str, Any]) -> dict[str, Any]:
    """Who the text is from: a model the app called (and which), a client outside it, or the author —
    and which client changed it last, when the present wording is a client's edit of somebody's text."""
    if not _has_text(section):
        return {}
    model = section.get("model")
    change = section.get("changed") if isinstance(section.get("changed"), dict) else {}
    if change.get("by") == report_record.CLIENT:
        client = str(change.get("name") or section.get("client") or "an external agent")
        # A first text is stamped with one clock reading for the chapter's origin and its last change.
        if not model and section.get("generated_at") and section["generated_at"] == change.get("at"):
            return {"origin": "client", "written_by": client}
        # Whose text it was before is on record only for a model's; the edit is the client's either way.
        return {**({"origin": "model", "written_by": str(model)} if model else {}), "edited_by": client}
    if model or section.get("source") == "ai":
        return {"origin": "model", **({"written_by": str(model)} if model else {})}
    return {"origin": "author"}


def _added(section: dict[str, Any]) -> dict[str, Any]:
    """The client that put the chapter into the report, while that is on record."""
    added = section.get("added") if isinstance(section.get("added"), dict) else {}
    return {"added_by": str(added["name"])} if added.get("by") == report_record.CLIENT and added.get("name") else {}


def _state(section: dict[str, Any]) -> str:
    if str(section.get("kind") or "prose") not in TEXT_KINDS:
        return "generated"
    return "written" if _has_text(section) else "empty"


def chapter_head(section: dict[str, Any], report: dict[str, Any], remedy: str | None = None) -> dict[str, Any]:
    """One chapter as the list shows it: what it is, where its text comes from, what may be done."""
    kind = str(section.get("kind") or "prose")
    allowed, why = may(section, report, remedy)
    head: dict[str, Any] = {
        "id": section.get("id"),
        "kind": kind,
        "title": chapter_name(section, normalise(report.get("lang"))),
        "state": _state(section),
        **_origin(section),
        **({"locked": True} if section.get("locked") else {}),
        **_added(section),
        "may": allowed,
    }
    if why:
        head["why"] = why
    if _has_text(section):
        head["characters"] = len(str(section.get("text") or ""))
    return head


#: What a listed report says while its numbers are not in memory: the list computes nothing, and
#: whether the model has moved under a chapter is a question about the numbers.
NOT_JUDGED = (
    'not computed: `may` rests on the chapters\' own state. action="read" computes the numbers and says '
    "under `freshness` which chapters the model has moved under — one that needs an update first is "
    "refused then."
)


def remedies(report: dict[str, Any], data: dict[str, Any]) -> dict[str, str]:
    """The staleness check's verdict for every chapter of `report` that has text, by chapter id."""
    known = report_gate.known_method_families()
    return {
        str(s.get("id")): report_release.judged(s, report, data, known)[1]
        for s in report.get("sections") or []
        if str(s.get("kind") or "prose") in TEXT_KINDS and _has_text(s)
    }


def listing(
    database: str, reports: list[dict[str, Any]], judged: dict[str, dict[str, str]] | None = None
) -> dict[str, Any]:
    """The reports of one model with their chapters, in document order, and the kinds each lacks.

    `judged` holds the staleness verdicts (`remedies`) of the reports whose numbers are in memory, by
    report id — None when the caller asked for none (it only looks something up by name). Such a
    report's chapters carry `freshness` and a `may` that knows it; any other report of a judged list
    says once that it was not judged, because its `may` then promises more than a read will keep.
    """
    out = []
    for report in reports:
        lang = normalise(report.get("lang"))
        sections = sorted(report.get("sections") or [], key=lambda s: s.get("order", 0))
        present = {str(s.get("kind") or "") for s in sections}
        verdicts = (judged or {}).get(str(report.get("id")))
        heads = []
        for s in sections:
            remedy = (verdicts or {}).get(str(s.get("id")))
            heads.append({**chapter_head(s, report, remedy), **({"freshness": remedy} if remedy else {})})
        out.append(
            {
                "id": report.get("id"),
                "name": str(report.get("name") or ""),
                "language": lang,
                "updated": report.get("updated"),
                **(
                    {"freshness": NOT_JUDGED}
                    if judged is not None and verdicts is None and any(_has_text(s) for s in sections)
                    else {}
                ),
                "chapters": heads,
                "missing_kinds": [
                    {
                        "kind": k.kind,
                        "title": kind_title(k.kind, lang),
                        **({"covers": k.covers} if k.covers else {}),
                        "text": "written" if k.prose else "comment under tables" if k.kind in TEXT_KINDS else "generated",
                    }
                    for k in report_kinds.KINDS
                    if k.kind not in present
                ],
            }
        )
    answer: dict[str, Any] = {"model": database, "reports": out}
    if not out:
        answer["note"] = (
            f"The model “{database}” has no report. Reports are created by the user on the Report page "
            "of the PrismLCA window; there is nothing to read until one exists."
        )
    return answer


def resolve_chapters(report: dict[str, Any], wanted: list[str] | None) -> list[dict[str, Any]]:
    """The chapters a caller named — by id, by kind or by title — in document order; all when none is named.

    Raises `KeyError` with the name nobody answers to, or with the kind several chapters share.
    """
    sections = sorted(report.get("sections") or [], key=lambda s: s.get("order", 0))
    if not wanted:
        return sections
    lang = normalise(report.get("lang"))
    picked: list[dict[str, Any]] = []
    for name in wanted:
        needle = str(name or "").strip()
        hits = [s for s in sections if s.get("id") == needle]
        if not hits:
            folded = needle.casefold()
            hits = [
                s for s in sections
                if str(s.get("kind") or "").casefold() == folded or chapter_name(s, lang).casefold() == folded
                or chapter_name(s, "en").casefold() == folded
            ]
        if len(hits) != 1:
            raise KeyError(needle if not hits else f"{needle} (names {len(hits)} chapters — use an id)")
        if hits[0] not in picked:
            picked.append(hits[0])
    return sorted(picked, key=lambda s: s.get("order", 0))


def reference_targets(
    report: dict[str, Any], data: dict[str, Any], blocks: list[dict[str, Any]] | None = None
) -> dict[str, dict[str, Any]]:
    """Every label a chapter may point at → what it is, what it shows and which chapter prints it.

    The offers (`report_prompts.renders_for`) say what a label stands for; whether the document
    carries it is read off the document itself where the caller has it (`blocks`). An offer is wider
    than the page: a chapter's own radar is offered while it is stored and drawn only while the
    report compares enough variants — a sentence pointing at it prints a gap, and its target says
    `printed: False`.
    """
    lang = normalise(report.get("lang"))
    printed = {str(b["label"]) for b in blocks or [] if b.get("label")}
    out: dict[str, dict[str, Any]] = {}
    for section in sorted(report.get("sections") or [], key=lambda s: s.get("order", 0)):
        for entry in report_prompts.renders_for(section, report, data):
            label = _label(entry.get("ref") or "")
            if label and label not in out:
                out[label] = {
                    "kind": str(entry.get("kind") or ""),
                    "shows": str(entry.get("shows") or ""),
                    "chapter": chapter_name(section, lang),
                    **({"printed": False} if blocks is not None and label not in printed else {}),
                }
    return out


def _label(ref: str) -> str:
    return ref[len("{{ref:") : -2] if ref.startswith("{{ref:") and ref.endswith("}}") else ""


def _rows(rows: list[list[Any]], limit: int = MAX_ROWS) -> dict[str, Any]:
    shown = [[str(cell) for cell in row] for row in rows[:limit]]
    return {"rows": shown, **({"rows_total": len(rows)} if len(rows) > limit else {})}


def renders(
    section: dict[str, Any],
    report: dict[str, Any],
    data: dict[str, Any],
    blocks: list[dict[str, Any]] | None,
    charts: dict[str, dict[str, Any]] | None,
    max_rows: int = MAX_ROWS,
) -> list[dict[str, Any]]:
    """The tables and figures printed with this chapter: the reference, what it shows, caption and rows.

    The offers come from the writer's own list (`report_prompts.renders_for`), so the references are
    the ones the gate accepts. `blocks` is the document (`report_render.render_sources`), which holds
    each table as printed and each figure's caption; `charts` what every figure plots
    (`report_figure_rows.drawn`). Without them an entry still names the reference and what it shows.
    """
    by_label = {str(b.get("label")): b for b in blocks or [] if b.get("label")}
    sid = str(section.get("id") or "")
    own_captions = _own_captions(section, data, normalise(report.get("lang")))
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for offer in report_prompts.renders_for(section, report, data):
        label = _label(offer.get("ref") or "")
        if not label or label in seen:
            continue
        seen.add(label)
        entry: dict[str, Any] = {"ref": offer["ref"], "kind": offer.get("kind") or "", "shows": offer.get("shows") or ""}
        block = by_label.get(label)
        if block is None:
            if blocks is not None:
                # Offered, and not in the document as it stands: a figure nobody draws for this data.
                entry["not_printed"] = True
        elif block.get("type") == "table":
            if block.get("caption"):
                entry["caption"] = str(block["caption"])
            entry["columns"] = [str(h) for h in block.get("headers") or []]
            entry.update(_rows(block.get("rows") or [], max_rows))
        elif block.get("type") == "figure":
            caption = own_captions.get(label) or str(block.get("caption") or "")
            if caption:
                entry["caption"] = caption
            chart = (charts or {}).get(str(block.get("key") or ""))
            if chart:
                if chart.get("unit"):
                    entry["unit"] = chart["unit"]
                entry["columns"] = list(chart.get("columns") or [])
                entry.update(_rows(chart.get("rows") or [], max_rows))
        out.append(entry)
    # Tables the chapter prints without a label of their own (a second parameter table loses its label
    # to the first): nothing can point at them, but a comment written under them should know them.
    for block in blocks or []:
        key = str(block.get("key") or "")
        if block.get("type") != "table" or not sid or not key.startswith(f"{sid}/"):
            continue
        if block.get("label") and str(block["label"]) in seen:
            continue
        entry = {"kind": "table", "shows": str(block.get("caption") or key[len(sid) + 1 :])}
        entry["columns"] = [str(h) for h in block.get("headers") or []]
        entry.update(_rows(block.get("rows") or [], max_rows))
        out.append(entry)
    return out


#: Typst the document's own sentences carry: an escaped character, bold and italics.
_ESCAPED = re.compile(r"\\([^A-Za-z0-9\s])")
_MARKED = re.compile(r"#(?:strong|emph)\[([^\[\]]*)\]")


def printed_words(section: dict[str, Any], blocks: list[dict[str, Any]] | None) -> str:
    """What a chapter without a text of its own prints in words: its sentences and notes, in order.

    The limitations chapter is the case: the study's declared limitations, what the checks find
    missing and the open review findings are sentences the document builds, and a reader who gets
    only "generated" cannot weigh them. Tables and figures are not repeated here — `renders` has them.
    The blocks are typeset source; what only the compiler understands is taken out for reading.
    """
    sid = section.get("id")
    lines: list[str] = []
    for block in blocks or []:
        if block.get("section") != sid:
            continue
        if block.get("type") == "heading" and int(block.get("level") or 1) > 1:
            lines.append(f"## {block.get('text') or ''}")
        elif block.get("type") in ("prose", "note") and str(block.get("text") or "").strip():
            lines.append(_ESCAPED.sub(r"\1", _MARKED.sub(r"\1", str(block["text"]))))
        elif block.get("type") == "kv":
            lines += [f"{pair[0]}: {pair[1]}" for pair in block.get("pairs") or [] if len(pair) == 2]
    return "\n\n".join(lines)


def _own_captions(section: dict[str, Any], data: dict[str, Any], lang: str) -> dict[str, str]:
    """The captions the author or a writer gave this chapter's own figures, as the page prints them,
    by figure label. A caption is prose with placeholders and pins of its own; the document's block
    holds it compiled, so it is worked out here for reading."""
    sid = str(section.get("id") or "")
    specs = list(section.get("figures") or [])
    labels = [report_prompts.figure_label(sid, i) for i in range(len(specs))]
    if not specs and section.get("figure"):
        specs, labels = [section["figure"]], [report_prompts.figure_label(sid, None)]
    pins = section.get("caption_bindings") if "caption_bindings" in section else section.get("bindings")
    out: dict[str, str] = {}
    for spec, label in zip(specs, labels, strict=True):
        if isinstance(spec, dict) and str(spec.get("caption") or "").strip():
            out[label] = report_bindings.resolve(str(spec["caption"]), data, lang, pins, plain=True)[0]
    return out


def brief(section: dict[str, Any], report: dict[str, Any]) -> dict[str, Any]:
    """What this chapter is for: the assignment the internal writer gets for its kind, and whether the
    text is the chapter itself or a comment under the chapter's tables."""
    kind = str(section.get("kind") or "prose")
    out: dict[str, Any] = {
        "assignment": section.get("prompt_override")
        or report_prompts.DEFAULT_PROMPTS.get(kind)
        or report_prompts.DEFAULT_PROMPTS["prose"],
        "comment_under_tables": kind not in report_kinds.PROSE_KINDS,
    }
    if report_kinds.BY_KIND[kind].summarising:
        # The summarising chapters are written from the others: which of them have text to sum up.
        out["sums_up"] = [str(s.get("title") or "") for s in report_plan.written_siblings(section, report)]
    return out


def document_brief(report: dict[str, Any], data: dict[str, Any]) -> dict[str, Any]:
    """What every chapter of this report is written under: which chapter covers what, where each
    framing fact is settled and each finding told, and the cautions the report's own situation raises.

    `told_elsewhere` keeps the brief's own name: the chapter assignments refer to it by that name."""
    lang = normalise(report.get("lang"))
    plan = report_plan.document_plan({}, report, lang)
    return {
        "chapters": plan["chapters"],
        "settled_in": plan["settled_elsewhere"],
        "told_elsewhere": plan["told_elsewhere"],
        "cautions": report_prompts.cautions(report, data),
        "functional_unit": str((data.get("study") or {}).get("functional_unit") or ""),
    }


def chapter(
    section: dict[str, Any],
    report: dict[str, Any],
    data: dict[str, Any],
    *,
    blocks: list[dict[str, Any]] | None = None,
    charts: dict[str, dict[str, Any]] | None = None,
    targets: dict[str, dict[str, str]] | None = None,
    known_families: list[str] | None = None,
    max_rows: int = MAX_ROWS,
) -> dict[str, Any]:
    """One chapter in full — see the module docstring for what each part is."""
    lang = normalise(report.get("lang"))
    kind = str(section.get("kind") or "prose")
    stored = str(section.get("text") or "")
    bindings = section.get("bindings") or {}
    known = known_families if known_families is not None else report_gate.known_method_families()
    # The judgement the report page and the export go by: one answer for whoever reads the chapter.
    found, remedy = report_release.judged(section, report, data, known) if stored.strip() else ([], "none")
    out = chapter_head(section, report, remedy)
    out["renders"] = renders(section, report, data, blocks, charts, max_rows)
    if kind not in TEXT_KINDS:
        out.pop("why", None)
        out["generated_from"] = GENERATED_FROM.get(kind, "the model")
        said = printed_words(section, blocks)
        if said:
            out["printed"] = said
        return out
    today = report_rebase.rebase(stored, data, bindings)
    out["text"] = today
    out["text_version"] = text_version(stored)
    if stored.strip():
        out["printed"] = report_bindings.resolve(stored, data, lang, bindings, plain=True)[0]
        entries = report_links.links(stored, today, data, lang, bindings, targets)
        for entry in entries:
            if entry["kind"] != "reference":
                continue
            label = entry["token"][len("{{ref:") : -2]
            if (entry.get("target") or {}).get("printed") is False:
                # Offered, and not in the document as it stands: the page prints a gap there.
                entry["missing"] = True
                entry["why"] = report_prompts.reference_gap(label, report)
            elif entry.get("missing"):
                entry["why"] = report_prompts.reference_gap(label, report)
        out["links"] = entries
        out["freshness"] = {
            "remedy": remedy,
            "reports": [str(f.get("message") or "") for f in found if str(f.get("message") or "").strip()],
        }
        review = report_review.current_review(section) or {}
        points = [
            {"quote": i.get("quote", ""), "problem": i.get("problem", "")}
            for i in review.get("issues") or []
            # A typed number kept for the author is a decision of theirs, not a reader's point — the
            # staleness check reports it above.
            if i.get("status") == "open" and i.get("origin") != report_typed_numbers.ORIGIN
        ]
        if points:
            out["open_points"] = points
        questions = open_questions(section, report)
        if questions:
            out["questions"] = questions
    instructions = str(section.get("extra_instructions") or "").strip()
    if instructions:
        out["author_instructions"] = instructions
    out["brief"] = brief(section, report)
    return out


def read(
    report: dict[str, Any],
    data: dict[str, Any],
    wanted: list[str] | None,
    *,
    blocks: list[dict[str, Any]] | None = None,
    snapshot_id: str = "",
    budget: int = ANSWER_CHARS,
    parts: list[str] | None = None,
    part_from: int = 0,
) -> dict[str, Any]:
    """The chapters a caller asked for, under the report's own head, in answers a client accepts.

    Cut at whole chapters once the answer passes `budget` characters: the chapters left over are named
    in `not_read`, in order, for the next call. A chapter that alone is larger than that is answered
    in its parts (`report_portions`), and says in `left_out` what the next call has to ask for.
    `parts` narrows every chapter to the parts named; `part_from` is where the first of them goes on.
    """
    lang = normalise(report.get("lang"))
    sections = resolve_chapters(report, wanted)
    names = report_portions.wanted_parts(parts)
    charts = report_figure_rows.drawn(report, data, lang)
    targets = reference_targets(report, data, blocks)
    known = report_gate.known_method_families()
    chapters: list[dict[str, Any]] = []
    left: list[dict[str, Any]] = []
    spent = 0
    for section in sections:
        if left:
            left.append(section)
            continue

        def whole(rows: int, section: dict[str, Any] = section) -> dict[str, Any]:
            return chapter(
                section, report, data, blocks=blocks, charts=charts, targets=targets, known_families=known, max_rows=rows
            )

        # Everything the caller asked for, however large — and only if that is more than an answer
        # holds, the chapter with its tables by their first rows, cut to its parts.
        view = report_portions.portion(whole(MAX_ROWS), 10**9, names, part_from)
        if report_portions.size(view) > budget:
            view = report_portions.portion(whole(TIGHT_ROWS), budget, names, part_from)
        cost = report_portions.size(view)
        if chapters and spent + cost > budget:
            left.append(section)
            continue
        chapters.append(view)
        spent += cost
    out: dict[str, Any] = {
        "report": {"id": report.get("id"), "name": str(report.get("name") or "")},
        "language": {"code": lang, "name": _LANGUAGES.get(lang, "English")},
        "snapshot_id": snapshot_id,
        # What every chapter is written under goes with the briefs, not with a call for links or rows.
        **({"document": document_brief(report, data)} if "brief" in names else {}),
        "chapters": chapters,
    }
    if left:
        out["not_read"] = {
            "chapters": [{"id": s.get("id"), "title": chapter_name(s, lang)} for s in left],
            "why": "the answer is cut at whole chapters to stay readable — read these with their ids in `chapters`",
        }
    return out


__all__ = [
    "ANSWER_CHARS",
    "GENERATED_FROM",
    "MAX_ROWS",
    "TEXT_KINDS",
    "TIGHT_ROWS",
    "brief",
    "chapter",
    "chapter_head",
    "document_brief",
    "listing",
    "may",
    "open_questions",
    "read",
    "reference_targets",
    "renders",
    "resolve_chapters",
]
