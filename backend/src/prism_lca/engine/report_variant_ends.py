"""A variant the prose names as the highest or the lowest — recorded when written, judged when the data moves.

A comparison report ranks its variants once per indicator (`results.<i>.subjects_by_score`). A chapter
can claim one of them the highest through a declaration, `{{rank:results.1.subjects_by_score.0}}`, and
the ranks verdict of `report_staleness` watches that. It can also say it in words — a summary wrote
„Den höchsten Wert liefert die Variante "Rezeptur tensidreich", den niedrigsten "Abwasser nur
Füllvolumen"“ — and nothing watched that sentence: it cites no path, and the leader rule of
`report_staleness` records only the report-wide rankings plus the ones a chapter cites, deliberately not
every indicator's. After one parameter change moved both ends, the chapter showed "the numbers moved;
the placeholders resolve them, the text stays valid", and two false sentences would have been approved
and printed.

A variant, unlike a contribution group, can be found in the prose by its name: its label follows the
report language (`report_translations` rewrites it), while a group's key does not. So this module keeps
both ends of every indicator's variant ranking in the chapter's record (`FIELD`, keyed by method label
so a reordered method list cannot slide one indicator's ends under another), and flags a sentence that
names a variant — in words or through `{{subjects.<n>.label}}` — carries a word for that end, and whose
variant held that end of some ranking when the chapter was written and holds it no longer. Tied to a
change that happened and to the member the sentence names, so it cannot become a permanent remark.

A record written before the field existed knows no ends. For it the question is asked of today's data
alone: a sentence calling a named variant the highest while none of the variants it names leads any
indicator is false whichever indicator it meant. That reading cannot see a variant that lost one
indicator and kept another — the record can — and it stops the moment the chapter is stored again.
"""

from __future__ import annotations

import bisect
import re
from typing import Any

from prism_lca.engine import report_claims, report_sentences
from prism_lca.engine import report_data as rd
from prism_lca.engine.report_claims_vocab import (
    COMPARATIVE_EXTREMES,
    COMPARATIVE_SUPERLATIVES,
    HIGHEST_EXTRA,
    LOWEST,
    ORDINALS,
    SUPERLATIVES,
    THAN,
)
from prism_lca.engine.report_i18n import normalise

#: The record key, and the finding kind that reports a broken claim.
FIELD = "variant_ends"
KIND = "variant_ends"

#: The two ends of a ranking, in the record and in a finding.
FIRST, LAST = "first", "last"

#: A label shorter than this is a word prose uses for other things ("A", "B"); matching it is noise.
_MIN_LABEL = 3

_SUBJECT_LABEL = re.compile(r"subjects\.(-?\d+)\.label")


def _identity(entry: Any) -> dict[str, Any] | None:
    """A ranked variant as the record keeps it: the identity, and the name a message prints."""
    if not isinstance(entry, dict) or not entry.get("variant"):
        return None
    return {"variant": entry["variant"], rd.LABEL_KEY: str(entry.get("label") or "")}


def ends_of(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """Method label -> the variants at the top and the bottom of that indicator's ranking today."""
    out: dict[str, dict[str, Any]] = {}
    for row in data.get("results") or []:
        ranked = row.get("subjects_by_score") if isinstance(row, dict) else None
        label = str(row.get("method_label") or "") if isinstance(row, dict) else ""
        if not label or not isinstance(ranked, list) or len(ranked) < 2:
            continue
        first, last = _identity(ranked[0]), _identity(ranked[-1])
        if first and last:
            out[label] = {FIRST: first, LAST: last}
    return out


def record(data: dict[str, Any]) -> dict[str, Any]:
    """What a chapter's record carries of this — nothing at all for a report without a comparison."""
    ends = ends_of(data)
    return {FIELD: ends} if ends else {}


def _end_spans(low: str, lang: str) -> dict[str, list[tuple[int, int]]]:
    """End -> where the sentence's words for it stand, through the gate's own matchers.

    The top is `SUPERLATIVES` plus the few words only a variant needs (`HIGHEST_EXTRA`); the bottom is
    `LOWEST`. A romance comparative ("plus faible que") is excused beside a "than", a word behind a
    denial or a hedge in its clause ("not the highest any more", "one of the highest") is no claim, and
    an ordinal ("zweithöchste", "the second-lowest") disarms the end — each as the gate's rule reads it.
    """
    code = normalise(lang)
    than = THAN.get(code, THAN["en"])
    compares = any(re.search(rf"\b{re.escape(report_claims.fold(w))}\b", low) for w in than)
    comparative = COMPARATIVE_SUPERLATIVES.get(code, ()) + COMPARATIVE_EXTREMES.get(code, ())
    top = SUPERLATIVES.get(code, SUPERLATIVES["en"]) + HIGHEST_EXTRA.get(code, HIGHEST_EXTRA["en"])
    ordinals = ORDINALS.get(code, ORDINALS["en"])
    out: dict[str, list[tuple[int, int]]] = {}
    for end, words in ((FIRST, top), (LAST, LOWEST.get(code, LOWEST["en"]))):
        claiming = tuple(w for w in words if not (compares and w in comparative))
        spans = report_claims._mention_spans(claiming, low)
        spans = [span for span in spans if span not in report_claims._denied_spans(spans, low, code)]
        if spans and not report_claims._disarming_ordinal(ordinals, words, low, code):
            out[end] = spans
    return out


def _named(
    sentence: str, low: str, place: list[int], data: dict[str, Any], bindings: dict[str, dict[str, Any]]
) -> list[tuple[int, int, dict[str, Any]]]:
    """(start, end, variant) for every variant the sentence names — by label in its words, or through a
    `{{subjects.<n>.label}}` — in the coordinates of `low`, the folded sentence with placeholders blanked."""
    found: list[tuple[int, int, dict[str, Any]]] = []
    for subject in data.get("subjects") or []:
        label = str(subject.get("label") or "").strip() if isinstance(subject, dict) else ""
        member = _identity(subject) if len(label) >= _MIN_LABEL else None
        if member:
            pattern = rf"(?<!\w){re.escape(report_claims.fold(label))}(?!\w)"
            found.extend((m.start(), m.end(), member) for m in re.finditer(pattern, low))
    # Labels nest — "Verpackung" inside "Verpackung schwer" — and the longer one is the name written.
    found = [
        n for n in found if not any(o[0] <= n[0] and n[1] <= o[1] and o[1] - o[0] > n[1] - n[0] for o in found)
    ]
    for match in rd.PLACEHOLDER.finditer(sentence):
        for path in rd.paths_in_token(match.group(1)):
            index = _SUBJECT_LABEL.fullmatch(path)
            # Through the pin, so the sentence names the variant it was written about, not today's index.
            pinned = rd.bound_lookup(f"subjects.{index.group(1)}", data, bindings) if index else None
            member = _identity(pinned)
            if member:
                start, stop = (bisect.bisect_left(place, at) for at in (match.start(), match.end()))
                found.append((start, stop, member))
    return found


def _claims(
    sentence: str, data: dict[str, Any], bindings: dict[str, dict[str, Any]], lang: str
) -> dict[str, list[dict[str, Any]]]:
    """End -> the named variants the sentence's words for that end are about.

    Each word is about the nearest variant in its own clause: „Den höchsten Wert liefert X, den
    niedrigsten Y" gives the top to X and the bottom to Y, and „Den höchsten Wert liefert Y vor X" — a
    correction that kept the old leader as the runner-up — gives the top to Y alone. Read as "every
    variant the sentence (or the clause) names", that sentence stayed condemned after it had been put
    right. The price is a list, „X und Y liegen am höchsten", which hands the word to Y only.

    A word whose clause names no variant borrows the nearest one, but never one another end word has
    in its own clause: in „Der Basiswert liegt eher an der Obergrenze, und das Szenario Y zeigt die
    Untergrenze" the upper bound is the baseline's, said in words that are no label, and Y is the
    lower bound's. Lent to the upper bound as well, Y was reported as "not the highest any more".

    A denial between the word and its variant takes the claim back — „Den höchsten Wert liefert nicht
    mehr X": the gate reads a denial only in front of the word, and this one stands behind it.
    """
    masked = rd.PLACEHOLDER.sub(lambda m: " " * len(m.group(0)), sentence)
    low, place = report_claims.folded(masked)
    spans = _end_spans(low, lang)
    named = _named(sentence, low, place, data, bindings) if spans else []
    if not named:
        return {}
    edges = [m.end() for m in report_claims._CLAUSE_EDGE.finditer(low)]
    denials = report_claims._DENIALS.get(normalise(lang), ())

    def clause(at: int) -> int:
        return bisect.bisect_right(edges, at)

    def nearest(names: list[tuple[int, int, Any]], start: int, stop: int) -> tuple[int, int, Any] | None:
        return min(names, key=lambda n: max(n[0] - stop, start - n[1], 0), default=None)

    words = [(end, start, stop) for end, where in spans.items() for start, stop in where]
    own = {
        (end, start): nearest([n for n in named if clause(n[0]) == clause(start)], start, stop)
        for end, start, stop in words
    }
    spoken = [n[2] for n in own.values() if n]
    out: dict[str, list[dict[str, Any]]] = {}
    for end, start, stop in words:
        near = own[(end, start)] or nearest([n for n in named if n[2] not in spoken], start, stop)
        between = low[min(stop, near[1]) : max(start, near[0])] if near else ""
        if near and near[2] not in out.get(end, []) and not any(re.search(p, between) for p in denials):
            out.setdefault(end, []).append(near[2])
    return out


def _cites_a_variant_ranking(sentence: str) -> bool:
    """Does the sentence cite `results.<i>.subjects_by_score` itself? Then the ranks verdict judges it."""
    for token in rd.placeholders_in(sentence):
        for path in rd.paths_in_token(token):
            split = rd.ranked_prefix(path)
            if split and rd.registry_key(split[0]) == "results.*.subjects_by_score":
                return True
    return False


def _same(a: Any, b: Any) -> bool:
    return isinstance(a, dict) and isinstance(b, dict) and rd.identity_matches(a, b)


def _scope(sentence: str, methods: list[str]) -> set[str]:
    """The indicators the sentence names in the words of their method labels — empty: it names none.

    Only where the prose uses those words, which is an English report: the labels are identifiers and
    are not translated, so „beim Klimawandel" names no label and leaves the claim about every indicator.
    """
    low = report_claims.fold(sentence)
    return {
        method
        for method in methods
        if re.search(rf"(?<!\w){re.escape(report_claims.fold(_indicator(method, methods)))}(?!\w)", low)
    }


def _lost(
    claims: dict[str, list[dict[str, Any]]], was: Any, now: dict[str, dict[str, Any]], scope: set[str]
) -> dict[str, dict[str, Any]]:
    """Method label -> {end: the variant that held it} for every place a variant the claim is about lost,
    within the indicators the sentence names (`_scope`), or all of them where it names none."""
    lost: dict[str, dict[str, Any]] = {}
    within = [method for method in now if not scope or method in scope]
    for end, about in sorted(claims.items()):
        if isinstance(was, dict):
            for method, held in was.items():
                if method not in within:
                    continue
                before = held.get(end) if isinstance(held, dict) else None
                today = (now.get(method) or {}).get(end)
                if today and any(_same(before, v) for v in about) and not _same(today, before):
                    lost.setdefault(method, {})[end] = before
        elif not any(_same(now[method].get(end), v) for method in within for v in about):
            # A record that predates the field: the claim stands against today alone (see the module).
            for method in within:
                lost.setdefault(method, {})[end] = about[0]
    return lost


def _indicator(method: str, methods: list[str]) -> str:
    """The indicator as a reader knows it: the middle part of the label where that alone is unique."""
    parts = [p.strip() for p in method.split("/")]
    middles = [m.split("/")[1].strip() for m in methods if m.count("/") >= 2]
    return parts[1] if len(parts) >= 3 and middles.count(parts[1]) == 1 else method


def _message(sentence: str, lost: dict[str, dict[str, Any]], now: dict[str, dict[str, Any]]) -> str:
    """One line per place that changed hands, the indicators it changed in grouped behind it."""
    groups: dict[tuple[str, str, str], list[str]] = {}
    names: dict[str, str] = {}
    for method, ends in lost.items():
        for end, before in ends.items():
            today = (now.get(method) or {}).get(end) or {}
            for who in (before, today):
                names[str(who.get("variant"))] = str(who.get(rd.LABEL_KEY) or "") or rd.describe_identity(who)
            groups.setdefault((end, str(before.get("variant")), str(today.get("variant"))), []).append(method)
    lines = []
    for (end, before, today), methods in sorted(groups.items()):
        where = (
            "in every indicator"
            if len(methods) == len(now) > 1
            else "in " + ", ".join(_indicator(m, list(now)) for m in methods)
        )
        place = "highest" if end == FIRST else "lowest"
        lines.append(f"the {place} variant is now {names[today]}, not {names[before]}, {where}")
    # The last sentence is the way out for a word that ranks something else ("die höchste Unsicherheit
    # betrifft X"). Without it a weak correction model, told only who leads now, put the new leader into
    # the uncertainty sentence and dropped its reason; with it, it left that sentence alone and still
    # corrected the real claims.
    return (
        f"“{report_claims._clip(sentence)}” names the highest or the lowest variant in words, and "
        f"{'; '.join(lines)}. Nothing in the sentence resolves, so no placeholder can put it right: "
        "name the variant that holds the place now, or drop the claim. If the word ranks something "
        "other than the variants' results, the sentence makes no such claim and needs no edit."
    )


def verdicts(
    words: str, bindings: dict[str, dict[str, Any]] | None, stored: Any, data: dict[str, Any], lang: str
) -> list[dict[str, Any]]:
    """A `review` finding for every sentence whose highest or lowest variant has changed hands."""
    now = ends_of(data)
    if not words or not now or not isinstance(stored, dict):
        return []
    was = stored.get(FIELD)
    found: list[dict[str, Any]] = []
    for raw in report_sentences.sentences(words):
        sentence = raw.strip()
        if not sentence or _cites_a_variant_ranking(sentence):
            continue
        claims = _claims(sentence, data, bindings or {}, lang)
        lost = _lost(claims, was, now, _scope(sentence, list(now))) if claims else {}
        if lost:
            found.append(
                {
                    "kind": KIND,
                    "severity": "review",
                    # Verbatim: the one handle `report_patch` can locate a sentence by that cites no path.
                    "sentence": sentence,
                    # What the record has to keep saying while this stands — see `kept`. On a record from
                    # before the field it is what the sentence claims, not who held the place.
                    "ends_was": lost,
                    **({} if isinstance(was, dict) else {"afresh": True}),
                    "message": _message(sentence, lost, now),
                }
            )
    return found


def kept(record: dict[str, Any], finding: dict[str, Any]) -> dict[str, Any]:
    """A fresh record with the ends an unanswered finding was raised against put back.

    A correction re-stamps the chapter; for a sentence it left alone, the fresh ends would say the place
    never changed hands and bury the finding (the lesson `report_staleness.keep_stale` is written on).

    A finding raised on a record from before the field has no history to put back, only what its
    sentence claims — and two such sentences calling two variants the highest would overwrite each
    other's claim in one record, the second burying the first. So the record goes on without ends, and
    every sentence stays judged against today, until a store leaves no such finding open.
    """
    if finding.get("afresh"):
        return {key: value for key, value in record.items() if key != FIELD}
    ends = {method: dict(held) for method, held in (record.get(FIELD) or {}).items() if isinstance(held, dict)}
    for method, held in (finding.get("ends_was") or {}).items():
        ends[method] = {**ends.get(method, {}), **held}
    return {**record, FIELD: ends}


def answered(
    finding: dict[str, Any],
    text: str,
    bindings: dict[str, dict[str, Any]] | None,
    data: dict[str, Any],
    lang: str,
) -> bool:
    """Whether a corrected text no longer makes the claim, judged against the ends the finding names —
    or against today alone where the finding was raised that way."""
    stored = {} if finding.get("afresh") else {FIELD: finding.get("ends_was") or {}}
    return not verdicts(text, bindings, stored, data, lang)


__all__ = ["FIELD", "KIND", "answered", "ends_of", "kept", "record", "verdicts"]
