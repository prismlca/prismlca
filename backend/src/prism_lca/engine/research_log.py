"""Web-research provenance, per model.

What the research tools found — the questions asked and the sourced findings that came back.
The full research answers live in the run's context and used to die with it: whatever did not fit
into a process comment was gone, and the report's bibliography could list only URLs that happened
to survive inside a comment (``_cited_sources``). Measured on the 2026-08-13 apple-sauce run: a
42,000-character research answer with two primary sources existed nowhere on disk an hour later.
This log keeps the provenance itself, so the References chapter can print what the study
*researched* — not just what a comment cites — and a chapter writer can say in words where a
figure came from.

It also keeps what the research could NOT settle. A bill-of-materials call writes its check — which
requested parts came back without a mass, the whole-product masses found, the versions the figures
rest on — even when it found no mass at all: the reviewer compares a booked figure against that, and
a check that left the frame open is as much a fact about the study as a mass that was found. A web
question writes its figure check the same way: why it ran, which weakly supported figures it took,
what it found for each, and what it cost.

Stored as one JSON file in the active project's ``prism_meta`` dir, keyed by foreground database —
the same pattern as chats and scenarios. Recording is idempotent per (question, finding text), so
a re-run of the same research does not double the list; a bill-of-materials check and a web figure
check are the exception and are appended every time, dated, because the log is a history of what was asked and found, not a
current state of knowledge. A part a bill-of-materials call finds again is still stored once — in the latest call's
entry. Not undoable on purpose: this is a log of what was looked up, like the chat itself, not a piece of the model.
"""
from __future__ import annotations

import math

from prism_lca.engine._store import JsonFileStore, now_z

#: Entries per model. Beyond this the oldest go first — a model researched in waves keeps the
#: recent evidence, and 80 questions is far past anything a study legitimately needs.
MAX_ENTRIES = 80
#: Findings per entry / sources per finding. The tools already condense; these only stop abuse. Every
#: mass a bill-of-materials call counts has to fit, or it is missing where the health check, the review
#: and the report look for it: up to three entries for each of twelve components plus 24 known parts
#: (60) and a recipe of up to forty substances, its trade forms split (100), with twenty to spare for the
#: other figures found for a part, which come last and are what a cut takes first.
#: bomLogEntry.test.ts holds the frontend's limits against this figure; health_bom and the review dossier
#: are sized for the hundred counted masses.
MAX_FINDINGS = 120
MAX_SOURCES = 5
#: Other figures kept per bill-of-materials part — as many as the research leg may give.
MAX_ALTERNATIVES = 4


#: The research legs' closed judgement vocabularies. Everything else is dropped, not stored: a
#: free-text class would be indistinguishable from a checked one, and "when unsure pick the lower"
#: only works over a closed set.
SOURCE_CLASSES = {"official", "industry", "media", "community"}
CONFIDENCES = {"high", "medium", "low"}
#: Who had a bill-of-materials figure before the call that logged it: the chat itself (a page it opened, its own
#: search, its own derivation) or the user. Absent: the research found it.
ORIGINS = {"assistant", "user"}

#: What the research was given besides the question — product, version, market, a given total mass.
#: The same question asked in two chats can mean two versions of a product; this tells them apart.
CONTEXT_CHARS = 300
#: How a bill-of-materials figure was derived (area × thickness × density), as the research leg wrote it.
NOTE_CHARS = 240
#: The note beside a part the check left open — what the leg did find instead.
OPEN_NOTE_CHARS = 200

#: The bill-of-materials check's closed vocabularies, as research_bom reports them.
REQUEST_STATUSES = {"with_mass", "partial", "no_mass", "product_mass_only", "failed"}
OPEN_REASONS = {"no_mass", "zero_mass", "unclear_mass", "whole_product_only", "failed"}
MASS_BASES = {"net", "gross", "unknown"}
#: Whole-product masses kept per check, and other versions of the product the sources showed.
MAX_TOTALS = 6
MAX_VERSIONS_SEEN = 3
#: Requested parts / open parts / version groups per check — research_bom asks for at most eight.
MAX_CHECK_ROWS = 12
#: A recipe's check: what it is of, which formulation, whether it closed — and the ingredients known from the
#: product that it lacks, and the trade forms split into their constituents.
RECIPE_KINDS = {"product", "frame", "unknown"}
#: The web research's figure check (research_web): a status per checked figure, how the pass ended, and how
#: many figures one check takes.
CHECK_STATUSES = {"confirmed", "differs", "not_comparable", "not_found", "not_checked"}
CHECK_OUTCOMES = {"done", "timeout", "failed", "stopped"}
MAX_CHECKED = 3
MASS_SOURCES = {"given", "researched"}
MAX_RECIPE_NAMES = 12


def _cut(value: object, limit: int) -> str:
    """Text bounded with a visible mark: a reader must see that and where a note was cut."""
    text = " ".join(str(value or "").split())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def _mass(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value)
    return None


def clean_bom_check(raw: object) -> dict | None:
    """Normalise what a bill-of-materials call reported about its own result, or ``None``.

    ``summary`` (the one sentence: what was summed, against which total, what is open), ``requests``
    (each requested component's status), ``unresolved`` (each open part with its reason), ``unsourced``
    (the figures it counted with no page behind them, by name), ``totals``
    (every whole-product mass found, with its scope, version and source) and ``versions`` (whether
    the figures rest on different versions, which entries sit on which, a few other versions seen).
    None of it is a finding: the health check never reads it, so a whole-product mass here can never
    be listed as a part mass.
    """
    if not isinstance(raw, dict):
        return None
    check: dict = {}
    summary = _cut(raw.get("summary"), 600)
    if summary:
        check["summary"] = summary
    requests = []
    for r in raw.get("requests") or []:
        if isinstance(r, dict) and str(r.get("component") or "").strip() and r.get("status") in REQUEST_STATUSES:
            requests.append({"component": _cut(r["component"], 120), "status": r["status"]})
    if requests:
        check["requests"] = requests[:MAX_CHECK_ROWS]
    open_parts = []
    for u in raw.get("unresolved") or []:
        if not (isinstance(u, dict) and str(u.get("component") or "").strip() and u.get("reason") in OPEN_REASONS):
            continue
        part = {"component": _cut(u["component"], 120), "reason": u["reason"]}
        note = _cut(u.get("note"), OPEN_NOTE_CHARS)
        if note:
            part["note"] = note
        open_parts.append(part)
    if open_parts:
        check["unresolved"] = open_parts[:MAX_CHECK_ROWS]
    unsourced = [_cut(n, 120) for n in (raw.get("unsourced") or []) if isinstance(n, str) and n.strip()]
    if unsourced:
        check["unsourced"] = unsourced[:MAX_CHECK_ROWS]
    totals = []
    for t in raw.get("totals") or []:
        mass = _mass(t.get("mass_kg")) if isinstance(t, dict) else None
        if mass is None:
            continue
        total: dict = {"mass_kg": mass, "basis": t.get("basis") if t.get("basis") in MASS_BASES else "unknown"}
        for key, limit in (("version", 120), ("source", 300)):
            value = _cut(t.get(key), limit)
            if value:
                total[key] = value
        totals.append(total)
    if totals:
        check["totals"] = totals[:MAX_TOTALS]
    versions = _clean_versions(raw.get("versions"))
    if versions:
        check["versions"] = versions
    recipe = _clean_recipe(raw.get("recipe"))
    if recipe:
        check["recipe"] = recipe
    return check or None


def _count(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def clean_figure_check(raw: object) -> dict | None:
    """What the figure check found for one finding, or ``None``: its ``status`` and, where a new page stated
    something, the figure as it stands there (``value``, ``unit``, ``refers_to``) with its ``source``, the page's
    class and whether it is a stronger or an independent source. Kept on the finding as ``check`` too, so whoever
    reads a finding — the reviewer, a report writer, the bibliography — reads its verdict with it.
    """
    if not isinstance(raw, dict) or raw.get("status") not in CHECK_STATUSES:
        return None
    row: dict = {"status": raw["status"]}
    for key, limit in (("value", 80), ("unit", 40), ("refers_to", 200), ("source", 300), ("note", 200)):
        value = _cut(raw.get(key), limit)
        if value:
            row[key] = value
    klass = str(raw.get("source_class") or "").strip().lower()
    if klass in SOURCE_CLASSES:
        row["source_class"] = klass
    for key in ("stronger_source", "independent", "cited_by_search"):
        if isinstance(raw.get(key), bool):
            row[key] = raw[key]
    return row


def clean_web_check(raw: object) -> dict | None:
    """Normalise a web question's figure check, or ``None``.

    ``figures`` (each checked statement with its ``status`` and, where a new page stated something, the
    figure as it stands there — ``value``, ``unit``, ``refers_to`` — with its ``source``, the page's class and
    whether it is a stronger or an independent source), ``trigger`` (findings, weak ones, ones marked direct),
    ``excluded_hosts`` (kept out of the check's search), ``usd``, ``requests``, ``ms`` and ``outcome``.
    A check without a single valid figure is no check.
    """
    if not isinstance(raw, dict):
        return None
    figures = []
    for f in raw.get("figures") or []:
        row = clean_figure_check(f)
        text = _cut(f.get("text"), 300) if isinstance(f, dict) else ""
        if row is None or not text:
            continue
        number = _count(f.get("finding"))
        figures.append({"text": text, **({"finding": number} if number else {}), **row})
    if not figures:
        return None
    check: dict = {
        "figures": figures[:MAX_CHECKED],
        "outcome": raw.get("outcome") if raw.get("outcome") in CHECK_OUTCOMES else "done",
    }
    trigger = raw.get("trigger")
    if isinstance(trigger, dict):
        counts = {k: _count(trigger.get(k)) for k in ("findings", "weak", "direct")}
        if all(v is not None for v in counts.values()):
            check["trigger"] = counts
    hosts = [_cut(h, 120) for h in (raw.get("excluded_hosts") or []) if isinstance(h, str) and h.strip()]
    if hosts:
        check["excluded_hosts"] = hosts[:10]
    usd = _number(raw.get("usd"))
    if usd is not None and usd >= 0:
        check["usd"] = usd
    for key in ("requests", "ms"):
        value = _count(raw.get(key))
        if value is not None:
            check[key] = value
    error = _cut(raw.get("error"), 120)
    if error:
        check["error"] = error
    return check


def _number(value: object) -> float | None:
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value == value and abs(value) != float("inf"):
        return float(value)
    return None


def _clean_recipe(raw: object) -> dict | None:
    """A researched recipe's own check: whether its lines closed against the total its source states
    (``closes`` true, false or null with its ``note``), the gap in percent and kilograms (negative = over),
    whether its ranges could reach the total, the mass it was scaled to, and what it lacks."""
    if not isinstance(raw, dict):
        return None
    of = _cut(raw.get("of"), 160)
    if not of:
        return None
    kept: dict = {"of": of, "closes": raw.get("closes") if isinstance(raw.get("closes"), bool) else None}
    for key, limit in (("formulation", 160), ("source", 300), ("note", 300)):
        value = _cut(raw.get(key), limit)
        if value:
            kept[key] = value
    if raw.get("kind") in RECIPE_KINDS:
        kept["kind"] = raw["kind"]
    for key in ("gap_pct", "gap_kg"):
        value = _number(raw.get(key))
        if value is not None:
            kept[key] = value
    if isinstance(raw.get("reachable_by_ranges"), bool):
        kept["reachable_by_ranges"] = raw["reachable_by_ranges"]
    mass = _mass(raw.get("mass_kg"))
    if mass is not None:
        kept["mass_kg"] = mass
        if raw.get("mass_source") in MASS_SOURCES:
            kept["mass_source"] = raw["mass_source"]
    for key in ("missing_ingredients", "split"):
        listed = raw.get(key) if isinstance(raw.get(key), list) else []
        names = [_cut(n, 120) for n in listed if str(n or "").strip()]
        if names:
            kept[key] = names[:MAX_RECIPE_NAMES]
    return kept


def _clean_versions(raw: object) -> dict | None:
    """Whether the check's figures rest on different versions of the product, which entries sit on
    which (``used``), and a few other versions the sources showed (``seen``)."""
    if not isinstance(raw, dict):
        return None
    kept: dict = {"conflict": raw.get("conflict") is True}
    used = []
    for u in raw.get("used") or []:
        if not (isinstance(u, dict) and str(u.get("version") or "").strip()):
            continue
        entries = [_cut(e, 120) for e in (u.get("entries") or []) if str(e or "").strip()]
        used.append({"version": _cut(u["version"], 120), "entries": entries[:MAX_CHECK_ROWS]})
    if used:
        kept["used"] = used[:MAX_CHECK_ROWS]
    seen = []
    for v in raw.get("seen") or []:
        if not (isinstance(v, dict) and str(v.get("version") or "").strip()):
            continue
        other: dict = {"version": _cut(v["version"], 120)}
        for key, limit in (("differs_by", 160), ("sold_by", 80), ("source", 300)):
            value = _cut(v.get(key), limit)
            if value:
                other[key] = value
        mass = _mass(v.get("mass_kg"))
        if mass is not None:
            other["mass_kg"] = mass
        seen.append(other)
    if seen:
        kept["seen"] = seen[:MAX_VERSIONS_SEEN]
    return kept if kept["conflict"] or used or seen else None


def _clean_finding(raw: object) -> dict | None:
    """Normalise one finding of a research entry, or ``None`` when it has no text (see ``clean_entry``)."""
    if isinstance(raw, str):
        raw = {"text": raw}
    if not isinstance(raw, dict):
        return None
    text = str(raw.get("text") or "").strip()
    if not text:
        return None
    sources = [str(s).strip()[:300] for s in (raw.get("sources") or []) if str(s).strip()]
    finding: dict = {"text": text[:400], "sources": sources[:MAX_SOURCES]}
    klass = str(raw.get("source_class") or "").strip().lower()
    if klass in SOURCE_CLASSES:
        finding["source_class"] = klass
    conf = str(raw.get("confidence") or "").strip().lower()
    if conf in CONFIDENCES:
        finding["confidence"] = conf
    note = str(raw.get("confidence_note") or "").strip()
    if note:
        finding["confidence_note"] = note[:160]
    # The search engine's excerpt of the cited page (Exa highlights), when the leg's provider
    # supplied one: the row a figure was read from, kept beside it. Text only, bounded.
    excerpt = str(raw.get("excerpt") or "").strip()
    if excerpt:
        finding["excerpt"] = excerpt[:400]
    component = str(raw.get("component") or "").strip()
    if component:
        finding["component"] = component[:120]
    mass = raw.get("mass_kg")
    if isinstance(mass, (int, float)) and not isinstance(mass, bool) and mass > 0:
        finding["mass_kg"] = float(mass)
    # Same stance as the vocabularies: a range is stored validated or not at all — it must be a
    # real [min, max] with room in it, or downstream scenario spreads would build on nonsense.
    rng = raw.get("mass_range_kg")
    if (
        isinstance(rng, (list, tuple))
        and len(rng) == 2
        and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in rng)
        and 0 < float(rng[0]) < float(rng[1])
    ):
        finding["mass_range_kg"] = [float(rng[0]), float(rng[1])]
    # Other figures the research found for the same part (another variant, another source): never summed, but
    # the model may rightly book one of them, so the health check names them on the part's row. Only beside
    # a figure of its own.
    alternatives = raw.get("alternatives_kg")
    if "mass_kg" in finding and isinstance(alternatives, (list, tuple)):
        kept = [
            float(v)
            for v in alternatives
            if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) and v > 0
        ]
        if kept:
            finding["alternatives_kg"] = kept[:MAX_ALTERNATIVES]
    derivation = _cut(raw.get("note"), NOTE_CHARS)
    if derivation:
        finding["note"] = derivation
    # Which version of the product a bill-of-materials figure belongs to (an EAN, a board thickness).
    version = _cut(raw.get("version"), 120)
    if version:
        finding["version"] = version
    if isinstance(raw.get("cited_by_search"), bool):
        finding["cited_by_search"] = raw["cited_by_search"]
    origin = str(raw.get("origin") or "").strip().lower()
    if origin in ORIGINS:
        finding["origin"] = origin
    # A bill-of-materials figure the research counted with no page behind it. Only where no source is kept:
    # a finding that has one is not unsourced, whatever the flag says.
    if raw.get("unsourced") is True and not sources:
        finding["unsourced"] = True
    # Of a mass merged from several contributions (one substance of a recipe), the kilograms no page backs —
    # only beside a source and below the whole mass, or it would say something else than it means.
    unbacked = raw.get("unsourced_kg")
    if (
        sources
        and "mass_kg" in finding
        and isinstance(unbacked, (int, float))
        and not isinstance(unbacked, bool)
        and 0 < unbacked < finding["mass_kg"]
    ):
        finding["unsourced_kg"] = float(unbacked)
    # What the figure check found for this finding (research_web), validated like the check in the entry's log.
    check = clean_figure_check(raw.get("check"))
    if check is not None:
        finding["check"] = check
    return finding


def clean_entry(item: object) -> dict | None:
    """Normalise one research entry into ``{question, findings: [{text, sources}], asked}``.

    A finding may additionally carry the leg's judgement (``source_class``, ``confidence``,
    ``confidence_note``), whether its source came back from the search engine (``cited_by_search``)
    and — for bill-of-materials research — the structured figure itself (``component``, ``mass_kg``,
    ``mass_range_kg`` when the sources gave a span rather than one number, ``alternatives_kg`` when they gave
    other figures for the same part) with its derivation (``note``), the product version it belongs to
    (``version``), who had it before the call when the research did not find it (``origin``) and whether no page
    backs it (``unsourced``, or ``unsourced_kg`` for the share of a merged
    mass), which is what lets the health check list the
    researched masses for whoever holds them against the model. The entry may carry the ``context`` the
    research was given and, for a bill-of-materials call, its ``bom_check`` — with a valid check an entry
    without findings is kept: a call that found no mass at all still says what it could not settle. A web
    question may carry its figure check (``web_check``, see ``clean_web_check``). All optional, all
    validated, none invented here.
    """
    if not isinstance(item, dict):
        return None
    question = str(item.get("question") or "").strip()
    if not question:
        return None
    findings: list[dict] = []
    for raw in (item.get("findings") or [])[: MAX_FINDINGS * 2]:
        finding = _clean_finding(raw)
        if finding is None:
            continue
        findings.append(finding)
        if len(findings) >= MAX_FINDINGS:
            break
    check = clean_bom_check(item.get("bom_check"))
    web_check = clean_web_check(item.get("web_check"))
    if not findings and check is None and web_check is None:
        return None
    entry: dict = {"question": question[:300], "findings": findings, "asked": now_z()}
    context = _cut(item.get("context"), CONTEXT_CHARS)
    if context:
        entry["context"] = context
    if check is not None:
        entry["bom_check"] = check
    if web_check is not None:
        entry["web_check"] = web_check
    return entry


def _add_alternatives(stored: dict, repeat: dict) -> bool:
    """Give a stored part the other figures a repeat of it found that it lacks; True when it took any.

    A repeat is the same text — the same part at the same counted figure — and is not stored again. What it
    found beside that figure is new all the same: a second research of the label that also met the direct print
    has to put the print's figure beside the label's, and the health check reads the other figures from the
    stored finding, never from the prose that documents them.
    """
    if "mass_kg" not in stored or not repeat.get("alternatives_kg"):
        return False
    have = list(stored.get("alternatives_kg") or [])
    new = [v for v in repeat["alternatives_kg"] if v not in have and v != stored["mass_kg"]]
    room = MAX_ALTERNATIVES - len(have)
    if not new or room <= 0:
        return False
    stored["alternatives_kg"] = have + new[:room]
    return True


def _add_check(stored: dict, repeat: dict) -> bool:
    """Give a stored finding the figure check a repeat of it brings, when it has none; True when it took it.

    The repeat is the same statement and is not stored again, but its check is new: without this, a figure checked
    on its second asking would keep reaching the reviewer and the report unchecked.
    """
    if "check" in stored or "check" not in repeat:
        return False
    stored["check"] = repeat["check"]
    return True


def _unbacked_kg(finding: dict) -> float:
    """How much of a finding's mass no page backs: all of it when it is unsourced, else its ``unsourced_kg``."""
    if finding.get("unsourced"):
        return float(finding.get("mass_kg") or math.inf)
    return float(finding.get("unsourced_kg") or 0.0)


def _add_sources(stored: dict, repeat: dict) -> bool:
    """Give a stored part the pages a repeat of it found when they back more of its mass; True when it took them.

    Without it, a part logged unsourced and researched again to the same figure with a page would stay marked
    unsourced for as long as the research is on record — the repeat is not stored again. The repeat's judgement
    and derivation belong to its page and come with it; what the stored finding found beside its figure stays.
    """
    if not repeat.get("sources") or _unbacked_kg(repeat) >= _unbacked_kg(stored):
        return False
    alternatives = stored.get("alternatives_kg")
    stored.clear()
    stored.update(repeat)
    if alternatives:
        _add_alternatives(stored, {"alternatives_kg": alternatives})
    return True


def _add_backed_verdict(stored: dict, repeat: dict) -> bool:
    """Mark a stored part's page as backed when a repeat of it brings that page backed by a lookup; True when it did.

    A part weighed with a page nobody had opened is stored with ``cited_by_search: false``; opened since and weighed
    again, it repeats with the same text and would not be stored again. Only "backed" travels this way, never the
    other direction: a later chat that has no record of a page says nothing against an earlier lookup.
    """
    if repeat.get("cited_by_search") is not True or stored.get("cited_by_search") is not False:
        return False
    if not set(repeat.get("sources") or []) & set(stored.get("sources") or []):
        return False
    stored["cited_by_search"] = True
    return True


def _add_user_statement(stored: dict, repeat: dict) -> bool:
    """Mark a stored part as stated by the user when a repeat of it says so; True when it changed.

    The user is then the figure's source, so it is no longer a mass counted without one. What its page says is left
    as it was: a user confirming a figure does not make the page behind it one that a lookup returned.
    """
    if repeat.get("origin") != "user" or stored.get("origin") == "user":
        return False
    stored["origin"] = "user"
    stored.pop("unsourced", None)
    return True


def _is_bom(entry: dict) -> bool:
    """Whether an entry is a bill-of-materials call's — the same test the review dossier makes."""
    return "bom_check" in entry or str(entry.get("question") or "").startswith("Bill of materials:")


def _take_over(entry: dict, fresh: list[dict], known: dict, stored: list[dict]) -> None:
    """Give a bill-of-materials call's entry every part it counted, the ones found before included.

    A part found again is one stored finding (merged with what the repeat brought), and it now lives in the entry
    of the latest call that found it — taken out of the entry that held it. That entry keeps its check and what
    only it found; one left with neither (logged before the checks existed) goes, its context with it — the part
    stands under the call that found it last. The readers rank a product's masses by the call they belong to: the
    health check prints the newest rows whole, the review dossier never only counts the newest call's. Left in the
    first entry, a part the latest call confirmed would be the first to be cut.
    """
    question = entry["question"]
    own = {id(f) for f in fresh}
    findings: list[dict] = []
    for f in entry["findings"]:
        if id(f) in own:
            findings.append(f)
            continue
        holder, held = known[(question, f["text"])]
        if any(x is held for x in findings):
            continue
        holder["findings"] = [x for x in holder["findings"] if x is not held]
        if not holder["findings"] and "bom_check" not in holder and "web_check" not in holder:
            stored[:] = [e for e in stored if e is not holder]
        findings.append(held)
    entry["findings"] = findings


def _restore_evicted(kept: list[dict], repeated: list[tuple[dict, list[dict]]]) -> None:
    """Give a new entry back the repeated findings whose first record the trim just evicted.

    A web finding asked again is stored once, in the entry that first found it. Once the log is full, the entry a
    repeat appends pushes the oldest out — possibly the one holding the finding the repeat confirmed — and the
    log would then hold neither copy. (A bill-of-materials repeat is in the new entry already: `_take_over`.)
    """
    present = {(e.get("question"), f.get("text")) for e in kept for f in e.get("findings") or []}
    for entry, dropped in repeated:
        if not any(e is entry for e in kept):
            continue
        back = [f for f in dropped if (entry["question"], f["text"]) not in present]
        if back:
            entry["findings"] = (back + entry["findings"])[:MAX_FINDINGS]
            present.update((entry["question"], f["text"]) for f in back)


class ResearchLogStore(JsonFileStore):
    FILENAME = "research_log.json"
    # A log: a half-written file from a hard kill must not stop the app — entries can be re-recorded.
    ON_ERROR = "empty_io"

    def _load(self) -> dict[str, list[dict]]:
        data = super()._load()
        return data if isinstance(data, dict) else {}

    def list(self, database: str) -> list[dict]:
        return list(self._load().get(database) or [])

    def record(self, database: str, entries: list) -> dict:
        """Append what is new, skip what is already there; returns ``{added, total}``.

        An entry with a bill-of-materials or a web figure check is appended every time: the check is that call's
        own result, and a repeat that found the same masses may still have settled a part or met another version.
        A finding is stored once all the same. A web question's entry keeps only its new findings; a
        bill-of-materials call's entry takes over the parts it found again from the entry that held them
        (``_take_over``), so the latest call holds everything it counted. A repeated part that brings other
        figures for it the stored one lacks hands them to the stored one (``_add_alternatives``), one that brings
        a page for a part stored without any hands that over too (``_add_sources``), one the user stated marks
        the stored part so (``_add_user_statement``), and one whose page a lookup now backs says so
        (``_add_backed_verdict``).
        """
        with self._lock:
            data = self._load()
            stored = list(data.get(database) or [])
            # Dedup key is (question, finding text): the same question asked again with a NEW finding
            # is worth keeping; the same finding twice is not. The value is (holding entry, finding).
            known = {
                (e.get("question"), f.get("text")): (e, f)
                for e in stored
                for f in e.get("findings") or []
            }
            added = 0
            widened = False
            repeated: list[tuple[dict, list[dict]]] = []
            for raw in entries or []:
                entry = clean_entry(raw)
                if entry is None:
                    continue
                fresh = [f for f in entry["findings"] if (entry["question"], f["text"]) not in known]
                for f in entry["findings"]:
                    if f not in fresh:
                        _holder, held = known[(entry["question"], f["text"])]
                        widened |= _add_sources(held, f)
                        widened |= _add_alternatives(held, f)
                        widened |= _add_check(held, f)
                        widened |= _add_user_statement(held, f)
                        widened |= _add_backed_verdict(held, f)
                if not fresh and "bom_check" not in entry and "web_check" not in entry:
                    continue
                if _is_bom(entry):
                    _take_over(entry, fresh, known, stored)
                else:
                    repeated.append((entry, [f for f in entry["findings"] if f not in fresh]))
                    entry["findings"] = fresh
                for f in entry["findings"]:
                    known[(entry["question"], f["text"])] = (entry, f)
                stored.append(entry)
                added += 1
            if added or widened:
                kept = stored[-MAX_ENTRIES:]
                _restore_evicted(kept, repeated)
                data[database] = kept
                self._save(data)
            return {"added": added, "total": len(data.get(database) or stored)}

    def replace(self, database: str, entries: list) -> None:
        """Restore a bundle's log verbatim (already normalised on the way out)."""
        with self._lock:
            data = self._load()
            cleaned = []
            for raw in entries or []:
                entry = clean_entry(raw)
                if entry:
                    # When it was asked, not when the bundle was imported: `clean_entry` stamps now.
                    asked = raw.get("asked") if isinstance(raw, dict) else None
                    if isinstance(asked, str) and asked.strip():
                        entry["asked"] = asked.strip()[:40]
                    cleaned.append(entry)
            if cleaned:
                data[database] = cleaned[-MAX_ENTRIES:]
                self._save(data)

    def rename_database(self, old: str, new: str) -> None:
        with self._lock:
            data = self._load()
            if old in data:
                data[new] = data.pop(old)
                self._save(data)

    def remove_database(self, database: str) -> None:
        with self._lock:
            data = self._load()
            if database in data:
                del data[database]
                self._save(data)

    def snapshot_database(self, database: str) -> list[dict]:
        return self.list(database)

    def restore_database(self, database: str, entries: list[dict]) -> None:
        """As stored, not through `replace`: that re-cleans what came from a bundle."""
        with self._lock:
            data = self._load()
            data.pop(database, None)
            if entries:
                data[database] = entries
            self._save(data)
