"""The provenance logs: what the build researched, and what its internal review concluded.

Both exist because a chat dies and a report does not: the researched sources feed the bibliography's
"Sources researched during modelling" table, and the review log is what lets a study whose
`critical_review` field claims an internal review actually show its outcome.
"""
from __future__ import annotations

from prism_lca.engine.report_brief_facts import brief_facts
from prism_lca.engine.report_checks import limitations_blocks
from prism_lca.engine.report_prompts import build_brief, placeholder_paths
from prism_lca.engine.report_sources import research_text, researched_sources
from prism_lca.engine.research_log import ResearchLogStore, clean_bom_check, clean_entry
from prism_lca.engine.review_log import (
    ReviewLogStore,
    gate_evidence,
    review_findings,
    tagged_findings,
)

ENTRY = {
    "question": "empty weight of the 500 g deposit jar",
    "findings": [
        {"text": "The MMP 500 g jar weighs 220 g (retailer datasheet).",
         "sources": ["https://example.org/jar"]},
    ],
}


# --- research log ------------------------------------------------------------


def test_research_log_records_and_deduplicates(project):
    store = ResearchLogStore()
    assert store.record("m1", [ENTRY]) == {"added": 1, "total": 1}
    # The same finding again is not a second row; a NEW finding under the same question is.
    assert store.record("m1", [ENTRY])["added"] == 0
    more = {"question": ENTRY["question"],
            "findings": [ENTRY["findings"][0],
                         {"text": "A second retailer lists the same 220 g.", "sources": ["https://example.org/b"]}]}
    assert store.record("m1", [more])["added"] == 1
    entries = store.list("m1")
    assert len(entries) == 2
    assert entries[1]["findings"] == [
        {"text": "A second retailer lists the same 220 g.", "sources": ["https://example.org/b"]}
    ]
    assert all(e["asked"] for e in entries)


def test_research_log_refuses_junk_and_follows_renames(project):
    store = ResearchLogStore()
    assert store.record("m2", [{"question": ""}, {"question": "q", "findings": []}, "nope"])["added"] == 0
    store.record("m2", [ENTRY])
    store.rename_database("m2", "m2b")
    assert store.list("m2") == []
    assert len(store.list("m2b")) == 1
    store.remove_database("m2b")
    assert store.list("m2b") == []


def test_clean_entry_stores_a_mass_range_validated_or_not_at_all():
    entry = clean_entry({
        "question": "q",
        "findings": [
            {"text": "roof canopy: 2.2 kg", "sources": ["https://e.org/a"],
             "mass_kg": 2.2, "mass_range_kg": [1.8, 2.6]},
            {"text": "cap: 0.0026 kg", "sources": ["https://e.org/b"],
             "mass_kg": 0.0026, "mass_range_kg": [2.6, 1.8]},  # inverted span
            {"text": "frame: 9 kg", "sources": ["https://e.org/c"],
             "mass_kg": 9, "mass_range_kg": ["8", 10]},  # a string is not a number
        ],
    })
    assert entry["findings"][0]["mass_range_kg"] == [1.8, 2.6]
    assert "mass_range_kg" not in entry["findings"][1]
    assert "mass_range_kg" not in entry["findings"][2]


def test_clean_entry_keeps_who_gave_a_figure_only_in_its_own_words():
    entry = clean_entry({
        "question": "Bill of materials: barrow",
        "findings": [
            {"text": "tub: 11 kg", "sources": ["https://e.org/t"], "origin": "assistant"},
            {"text": "wheel: 2.5 kg", "sources": [], "origin": "USER"},
            {"text": "frame: 6 kg", "sources": ["https://e.org/f"], "origin": "the internet"},
        ],
    })
    assert [f.get("origin") for f in entry["findings"]] == ["assistant", "user", None]


def test_clean_entry_keeps_the_engine_excerpt_bounded():
    entry = clean_entry({
        "question": "q",
        "findings": [
            {"text": "cap 2.5 g", "sources": ["https://a.de"], "excerpt": "  " + "x" * 1000},
            {"text": "no excerpt", "sources": ["https://b.de"], "excerpt": ""},
        ],
    })
    assert entry is not None
    assert len(entry["findings"][0]["excerpt"]) == 400
    assert "excerpt" not in entry["findings"][1]


def test_clean_entry_keeps_every_mass_of_the_largest_bill_of_materials():
    # 36 researched entries, 24 known parts and a recipe of 40 substances: everything such a call counts.
    counted = [{"text": f"part {i}: 1 kg", "sources": [f"https://a.de/{i}"], "mass_kg": 1.0} for i in range(100)]
    others = [{"text": f"Alternative figure {i}", "sources": [f"https://b.de/{i}"]} for i in range(30)]
    entry = clean_entry({"question": "Bill of materials: x", "findings": counted + others})
    assert entry is not None
    assert [f["text"] for f in entry["findings"][:100]] == [f["text"] for f in counted]
    assert len(entry["findings"]) == 120


#: A bill-of-materials call that found no mass at all, as research.ts logs it (T4/T5 shape).
BOM_NO_MASS = {
    "question": "Bill of materials: Schwerlastregal Atlas 176 x 90 x 40 cm",
    "context": "Avasco Atlas, verzinkt, 5 Holzböden; market NL/DE. " + "x" * 400,
    "findings": [],
    "bom_check": {
        "summary": "0 of 3 requested components came back with a mass of their own; parts sum to 0 kg. "
                   "The whole-product masses the research found disagree, so none was used — not judged.",
        "requests": [{"component": "Stahlrahmen", "status": "no_mass"},
                     {"component": "Füße", "status": "failed"},
                     {"component": "Gesamtgewicht", "status": "product_mass_only"},
                     {"component": "Böden", "status": "guessed"}],  # not a status: dropped
        "unresolved": [{"component": "Stahlrahmen", "reason": "no_mass", "note": "frame " * 80},
                       {"component": "Füße", "reason": "failed"},
                       {"component": "Böden", "reason": "lost"}],  # not a reason: dropped
        "totals": [{"mass_kg": 13, "basis": "net", "version": "EAN 5400431601480",
                    "source": "https://www.praxis.nl/x/10322182"},
                   {"mass_kg": 24, "basis": "sideways", "source": "https://buchmann.ch/atlas"},
                   {"mass_kg": 0, "basis": "net"}],  # no mass: dropped
        "versions": {"conflict": True,
                     "used": [{"version": "EAN 5400431601459", "entries": ["Böden"]},
                              {"version": "EAN 5400431601480", "entries": ["total 13 kg"]}],
                     "seen": [{"version": f"v{i}", "mass_kg": 14.1} for i in range(5)]},
    },
}


def test_a_bom_call_without_any_mass_leaves_its_check(project):
    store = ResearchLogStore()
    assert store.record("bom1", [BOM_NO_MASS]) == {"added": 1, "total": 1}
    (entry,) = store.list("bom1")
    assert entry["findings"] == []
    check = entry["bom_check"]
    assert check["summary"].startswith("0 of 3 requested components")
    assert [r["status"] for r in check["requests"]] == ["no_mass", "failed", "product_mass_only"]
    assert [u["reason"] for u in check["unresolved"]] == ["no_mass", "failed"]
    # The note is cut with a mark, not mid-word without one.
    assert len(check["unresolved"][0]["note"]) <= 200 and check["unresolved"][0]["note"].endswith("…")
    assert [(t["mass_kg"], t["basis"]) for t in check["totals"]] == [(13.0, "net"), (24.0, "unknown")]
    assert check["totals"][0]["version"] == "EAN 5400431601480"
    assert check["versions"]["conflict"] is True
    assert check["versions"]["used"][1] == {"version": "EAN 5400431601480", "entries": ["total 13 kg"]}
    assert len(check["versions"]["seen"]) == 3
    assert len(entry["context"]) == 300 and entry["context"].endswith("…")


def test_a_bom_call_repeated_with_the_same_findings_is_a_second_dated_entry(project):
    store = ResearchLogStore()
    part = {"text": "5 Holzböden (HDF, 5 mm) (5 pieces): 7.65 kg", "sources": ["https://www.praxis.nl/x/10119671"],
            "component": "5 Holzböden", "mass_kg": 7.65,
            "note": "0.9 × 0.4 × 0.005 m × 850 kg/m³ = 1.53 kg per board", "cited_by_search": False}
    call = {**BOM_NO_MASS, "findings": [part]}
    assert store.record("bom2", [call])["added"] == 1
    assert store.record("bom2", [call])["added"] == 1
    first, second = store.list("bom2")
    # The finding is not stored twice; the check is — the log keeps each call, not a current state. The part lives
    # in the latest call's entry, the earlier one keeps its check.
    assert first["findings"] == [] and second["bom_check"] == first["bom_check"]
    assert second["findings"][0]["note"].startswith("0.9 × 0.4")
    assert second["findings"][0]["cited_by_search"] is False
    assert second["asked"]
    # A web question asked again with nothing new is still not a second row.
    assert store.record("bom2", [ENTRY])["added"] == 1
    assert store.record("bom2", [ENTRY])["added"] == 0


#: A web question with its figure check, as research.ts logs it.
WEB_CHECKED = {
    "question": "Welcher Anteil des Stahlschrotts aus Gartengeräten wird recycelt?",
    "findings": [
        {"text": "Garden tools: 60 % recycled (https://blog.example/b)", "sources": ["https://blog.example/b"],
         "source_class": "media", "confidence": "low"},
    ],
    "web_check": {
        "trigger": {"findings": 1, "weak": 1, "direct": 0},
        "figures": [
            {"finding": 1, "text": "Garden tools: 60 % recycled", "status": "differs", "value": 52.2, "unit": "%",
             "refers_to": "steel, Germany, 2021", "source": "https://gov.example/t", "source_class": "official",
             "stronger_source": True, "independent": "yes", "note": "n" * 300},
            {"finding": 2, "text": "Lifetime 8 years", "status": "guessed"},  # not a status: dropped
            {"finding": 3, "text": "", "status": "not_found"},  # no statement: dropped
            {"finding": 4, "text": "Mass 12 kg", "status": "not_checked"},
        ],
        "excluded_hosts": ["blog.example", 7],
        "usd": 0.0123,
        "requests": 1,
        "ms": 41000,
        "outcome": "sideways",
        "error": None,
    },
}


def test_a_web_question_keeps_its_figure_check(project):
    store = ResearchLogStore()
    assert store.record("web1", [WEB_CHECKED])["added"] == 1
    (entry,) = store.list("web1")
    check = entry["web_check"]
    assert [f["status"] for f in check["figures"]] == ["differs", "not_checked"]
    first = check["figures"][0]
    assert first["value"] == "52.2" and first["refers_to"] == "steel, Germany, 2021"
    assert first["source_class"] == "official" and first["stronger_source"] is True
    # Only a real yes or no is kept; the leg's word is turned into one before it is logged.
    assert "independent" not in first
    assert len(first["note"]) == 200 and first["note"].endswith("…")
    assert check["trigger"] == {"findings": 1, "weak": 1, "direct": 0}
    assert check["excluded_hosts"] == ["blog.example"]
    assert (check["usd"], check["requests"], check["ms"]) == (0.0123, 1, 41000)
    assert check["outcome"] == "done" and "error" not in check
    # Asked again, the same finding is not stored twice; the check is — it is that call's own result.
    assert store.record("web1", [WEB_CHECKED])["added"] == 1
    second = store.list("web1")[1]
    assert second["findings"] == [] and second["web_check"]["figures"][0]["status"] == "differs"


#: A finding as research_web logs it after the figure check contradicted it.
CONTRADICTED = {
    "question": "Textiles reused or recycled?",
    "findings": [
        {"text": "Over 90 % of collected textiles are reused or recycled (https://verband.example/info)",
         "sources": ["https://verband.example/info"], "source_class": "industry", "confidence": "low",
         "check": {"status": "differs", "value": "88", "unit": "%", "refers_to": "collected textiles, Germany, 2023",
                   "source": "https://www.bmuv.de/faq", "source_class": "official", "stronger_source": True,
                   "independent": True, "cited_by_search": True, "extra": "dropped"}},
    ],
}


def test_a_finding_keeps_its_check_and_a_repeat_hands_one_over(project):
    store = ResearchLogStore()
    store.record("chk", [CONTRADICTED])
    (entry,) = store.list("chk")
    check = entry["findings"][0]["check"]
    assert check["status"] == "differs" and check["source"] == "https://www.bmuv.de/faq" and "extra" not in check
    assert clean_entry({**CONTRADICTED, "findings": [{**CONTRADICTED["findings"][0],
                                                        "check": {"status": "maybe"}}]})["findings"][0].get("check") is None
    # Logged first without a check, then asked again and checked: the stored finding takes the check.
    plain = {**CONTRADICTED, "findings": [{k: v for k, v in CONTRADICTED["findings"][0].items() if k != "check"}]}
    store.record("chk2", [plain])
    store.record("chk2", [CONTRADICTED])
    stored = store.list("chk2")
    assert len(stored) == 1 and stored[0]["findings"][0]["check"]["status"] == "differs"


def test_the_report_reads_a_check_beside_its_finding(project):
    data = {"web_research": [clean_entry(CONTRADICTED)]}
    # The page the check read on is a consulted source like the finding's own.
    assert [u for u, _ in researched_sources(data)] == ["https://verband.example/info", "https://www.bmuv.de/faq"]
    finding = brief_facts(data)["web_research"][0]["findings"][0]
    assert finding["check"] == {"status": "differs", "value": "88", "unit": "%",
                                "refers_to": "collected textiles, Germany, 2023", "source": "https://www.bmuv.de/faq",
                                "stronger_source": True, "independent": True}
    # Its figure may be quoted like the finding's own.
    assert "88" in research_text(data) and "collected textiles, Germany, 2023" in research_text(data)
    # A check that found nothing adds no source.
    nothing = {"web_research": [{**CONTRADICTED, "findings": [{**CONTRADICTED["findings"][0],
                                                               "check": {"status": "not_found", "source": "https://x.example"}}]}]}
    assert [u for u, _ in researched_sources(nothing)] == ["https://verband.example/info"]


def test_a_figure_check_without_a_valid_figure_is_no_check(project):
    entry = clean_entry({**WEB_CHECKED, "web_check": {"figures": [{"text": "x", "status": "maybe"}]}})
    assert entry is not None and "web_check" not in entry
    assert clean_entry({"question": "q", "findings": [], "web_check": {"figures": []}}) is None


def test_a_repeat_keeps_its_finding_when_the_full_log_evicts_the_first_record(project):
    from prism_lca.engine.research_log import MAX_ENTRIES

    store = ResearchLogStore()
    part = {"text": "frame: 9 kg", "sources": ["https://e.org/a"], "component": "frame", "mass_kg": 9}
    call = {"question": "Bill of materials: rack", "findings": [part], "bom_check": {"summary": "checked"}}
    store.record("full", [call])
    store.record("full", [{"question": f"q{i}", "findings": [{"text": f"f{i}"}]} for i in range(MAX_ENTRIES - 1)])
    assert len(store.list("full")) == MAX_ENTRIES
    store.record("full", [call])  # the log is full: the first BOM entry goes
    entries = store.list("full")
    assert len(entries) == MAX_ENTRIES
    assert [f["text"] for e in entries for f in e["findings"] if e["question"] == "Bill of materials: rack"] == [
        "frame: 9 kg"
    ]
    assert entries[-1]["findings"][0]["mass_kg"] == 9.0
    # A web question asked again with its figure check keeps its first record; evicted, it comes back with the repeat.
    store.record("full-web", [WEB_CHECKED])
    store.record("full-web", [{"question": f"q{i}", "findings": [{"text": f"f{i}"}]} for i in range(MAX_ENTRIES - 1)])
    store.record("full-web", [WEB_CHECKED])
    entries = store.list("full-web")
    assert len(entries) == MAX_ENTRIES and entries[-1]["question"] == WEB_CHECKED["question"]
    assert [f["text"] for f in entries[-1]["findings"]] == [WEB_CHECKED["findings"][0]["text"]]


def _parts(prefix: str, n: int, *, start: int = 0) -> list[dict]:
    return [{"text": f"{prefix} {i}: {1 + i / 100:g} kg", "sources": [f"https://e.org/{prefix}/{i}"],
             "component": f"{prefix} {i}", "mass_kg": 1 + i / 100} for i in range(start, start + n)]


def _call(product: str, findings: list[dict], summary: str = "checked") -> dict:
    return {"question": f"Bill of materials: {product}", "findings": findings, "bom_check": {"summary": summary}}


def test_a_bom_call_that_finds_parts_again_holds_every_part_it_counted(project):
    """The readers rank a product's masses by the call they belong to — the health check prints the newest rows whole,
    the review dossier never only counts the newest call's. A part found again lives in the latest call's entry, in
    the order that call gave it, and the earlier call keeps its check and what it alone found."""
    store = ResearchLogStore()
    first = _parts("part", 100)
    store.record("again", [_call("rack", first, "first")])
    store.record("again", [_call("shelf", _parts("board", 25), "shelf")])
    # A third call finds 99 of the hundred again, in another order, and one new part.
    again = [*reversed(first[1:]), *_parts("new", 1)]
    assert store.record("again", [_call("rack", again, "third")]) == {"added": 1, "total": 3}
    rack1, shelf, rack3 = store.list("again")
    assert [f["text"] for f in rack1["findings"]] == [first[0]["text"]] and rack1["bom_check"]["summary"] == "first"
    assert len(shelf["findings"]) == 25
    assert [f["text"] for f in rack3["findings"]] == [f["text"] for f in again]
    # The last one found too: nothing of the first call's parts is left with it but its check.
    store.record("again", [_call("rack", first, "fourth")])
    entries = store.list("again")
    assert [len(e["findings"]) for e in entries] == [0, 25, 1, 100]
    assert [e["bom_check"]["summary"] for e in entries] == ["first", "shelf", "third", "fourth"]
    assert [f["text"] for f in entries[-1]["findings"]] == [f["text"] for f in first]


def test_a_part_found_again_moves_with_what_the_log_knows_of_it(project):
    """The stored finding moves — merged with the repeat — never the raw repeat: a page, other figures and the user's
    statement it gained stay with it. Several calls in one record pass it on to the last."""
    store = ResearchLogStore()
    sourced = {"text": "frame: 9 kg", "sources": ["https://e.org/f"], "component": "frame", "mass_kg": 9,
               "source_class": "official", "alternatives_kg": [8.5]}
    store.record("merge", [_call("rack", [sourced])])
    bare = {"text": "frame: 9 kg", "sources": [], "unsourced": True, "component": "frame", "mass_kg": 9}
    stated = {**bare, "origin": "user", "unsourced": False, "alternatives_kg": [9.4]}
    store.record("merge", [_call("rack", [bare], "second"), _call("rack", [stated], "third")])
    entries = store.list("merge")
    assert [len(e["findings"]) for e in entries] == [0, 0, 1]
    held = entries[-1]["findings"][0]
    assert held["sources"] == ["https://e.org/f"] and held["source_class"] == "official"
    assert held["alternatives_kg"] == [8.5, 9.4] and held["origin"] == "user" and "unsourced" not in held
    # Another product's part of the same text, and another figure for the same part, are other findings.
    store.record("merge", [_call("stand", [sourced]), _call("rack", [{**sourced, "text": "frame: 9.2 kg"}])])
    entries = store.list("merge")
    assert [(e["question"], [f["text"] for f in e["findings"]]) for e in entries[-3:]] == [
        ("Bill of materials: rack", ["frame: 9 kg"]),
        ("Bill of materials: stand", ["frame: 9 kg"]),
        ("Bill of materials: rack", ["frame: 9.2 kg"]),
    ]


def test_an_entry_left_with_nothing_of_its_own_goes(project):
    """An entry without a check (logged before the checks existed, or from a bundle) whose every part a later call
    found again holds nothing any more, and goes; with a check it stays, for the check is that call's own result."""
    store = ResearchLogStore()
    store.replace("legacy", [{"question": "Bill of materials: rack", "findings": _parts("part", 3),
                              "context": "EAN 1", "asked": "2026-11-01T18:00:00Z"}])
    store.record("legacy", [_call("rack", _parts("part", 2))])
    assert [len(e["findings"]) for e in store.list("legacy")] == [1, 2]
    store.record("legacy", [_call("rack", _parts("part", 3))])
    checked, latest = store.list("legacy")
    assert checked["findings"] == [] and checked["bom_check"] == {"summary": "checked"}
    # Its context goes with it: the parts stand under the call that found them last.
    assert len(latest["findings"]) == 3 and "context" not in latest


def test_a_repeated_part_hands_the_stored_one_the_other_figures_it_found(project):
    """The second research of the label counted the same 0.6 g and also met the direct print. The repeat is not
    stored again, so its other figure goes to the stored finding — the health check reads it only there."""
    store = ResearchLogStore()
    label = {"text": "label (PP): 0.0006 kg", "sources": ["https://e.org/l"], "component": "label",
             "mass_kg": 0.0006}
    call = {"question": "Bill of materials: soap", "findings": [label], "bom_check": {"summary": "checked"}}
    store.record("alt", [call])
    store.record("alt", [{**call, "findings": [{**label, "alternatives_kg": [0.00015, 0.0006]}]}])
    first, second = store.list("alt")
    # The counted figure itself is no other figure; the part moved to the second entry, the first keeps its check.
    assert second["findings"][0]["alternatives_kg"] == [0.00015] and first["findings"] == []
    # An entry without a check that repeats with nothing new still writes nothing; one that only widens a part is saved.
    assert store.record("alt", [{"question": "Bill of materials: soap", "findings": [label]}])["added"] == 0
    store.record("alt", [{"question": "Bill of materials: soap", "findings": [{**label, "alternatives_kg": [0.0008]}]}])
    assert store.list("alt")[1]["findings"][0]["alternatives_kg"] == [0.00015, 0.0008]
    assert len(store.list("alt")) == 2


def test_a_part_counted_without_a_source_is_kept_marked_and_named_in_its_check(project):
    entry = clean_entry({
        "question": "Bill of materials: rack",
        "findings": [
            {"text": "shelves (HDF): 4 kg", "sources": [], "unsourced": True, "component": "shelves", "mass_kg": 4},
            # A finding that keeps a page is not unsourced, whatever the flag says; only a real true counts.
            {"text": "frame: 9 kg", "sources": ["https://e.org/f"], "unsourced": True},
            {"text": "feet: 0.4 kg", "sources": [], "unsourced": "yes"},
        ],
        "bom_check": {"summary": "checked", "unsourced": ["shelves", "", 7, "x" * 300]},
    })
    shelves, frame, feet = entry["findings"]
    assert shelves == {"text": "shelves (HDF): 4 kg", "sources": [], "unsourced": True, "component": "shelves",
                       "mass_kg": 4.0}
    assert "unsourced" not in frame and "unsourced" not in feet
    assert entry["bom_check"]["unsourced"] == ["shelves", "x" * 119 + "…"]


def test_the_share_of_a_merged_mass_without_a_page_is_kept_only_where_it_means_that(project):
    def water(**more) -> dict:
        return clean_entry({"question": "Bill of materials: soap", "findings": [
            {"text": "water (91.9 %): 0.4595 kg", "component": "water", "mass_kg": 0.4595, **more}]})["findings"][0]

    assert water(sources=["https://s.example/sles"], unsourced_kg=0.35)["unsourced_kg"] == 0.35
    # Without a source the whole mass is unsourced; at or above the mass, or not a number, it says something else.
    for bad in ({"sources": [], "unsourced_kg": 0.35}, {"sources": ["https://s"], "unsourced_kg": 0.4595},
                {"sources": ["https://s"], "unsourced_kg": True}, {"sources": ["https://s"], "unsourced_kg": -1}):
        assert "unsourced_kg" not in water(**bad)


def test_a_repeated_part_with_a_page_hands_it_to_the_one_stored_without(project):
    """Logged unsourced, researched again to the same figure with a page: the repeat is not stored again, so its
    page goes to the stored finding — or the health check would call the part unsourced for as long as it is on
    record. A repeat without a page takes nothing from a stored part that has one."""
    store = ResearchLogStore()
    bare = {"text": "shelves (HDF): 4 kg", "sources": [], "unsourced": True, "component": "shelves", "mass_kg": 4,
            "alternatives_kg": [4.4]}
    call = {"question": "Bill of materials: rack", "findings": [bare], "bom_check": {"summary": "first"}}
    store.record("src", [call])
    sourced = {"text": "shelves (HDF): 4 kg", "sources": ["https://e.org/s"], "component": "shelves", "mass_kg": 4,
               "source_class": "industry", "note": "manufacturer sheet", "alternatives_kg": [3.8]}
    store.record("src", [{**call, "findings": [sourced], "bom_check": {"summary": "second"}}])
    first, second = store.list("src")
    held = second["findings"][0]
    assert held["sources"] == ["https://e.org/s"] and "unsourced" not in held
    assert held["source_class"] == "industry" and held["note"] == "manufacturer sheet"
    # What the stored finding found beside its figure stays beside the repeat's.
    assert held["alternatives_kg"] == [3.8, 4.4]
    assert first["findings"] == []
    # Moving on to a third call that brings the bare figure again, the part keeps its page.
    store.record("src", [{**call, "findings": [bare], "bom_check": {"summary": "third"}}])
    assert store.list("src")[2]["findings"][0]["sources"] == ["https://e.org/s"]
    assert "unsourced" not in store.list("src")[2]["findings"][0]
    # A substance of which only some kilograms had a page takes a repeat whose pages back all of it.
    partial = {"text": "water (91.9 %): 0.4595 kg", "sources": ["https://s/sles"], "unsourced_kg": 0.35,
               "component": "water", "mass_kg": 0.4595}
    soap = {"question": "Bill of materials: soap", "findings": [partial], "bom_check": {"summary": "first"}}
    store.record("src", [soap])
    store.record("src", [{**soap, "findings": [{**partial, "unsourced_kg": None, "sources": ["https://s/mp01"]}]}])
    held = [e for e in store.list("src") if e["question"] == "Bill of materials: soap"][-1]["findings"][0]
    assert held["sources"] == ["https://s/mp01"] and "unsourced_kg" not in held


def test_a_bom_check_keeps_the_recipe_and_whether_it_closed(project):
    check = clean_bom_check({
        "summary": "The recipe of liquid soap does NOT close",
        "recipe": {"of": "liquid soap (contents of the pouch)", "formulation": "MP-01", "kind": "frame",
                   "source": "https://pcc.example/mp01.pdf", "closes": False, "note": "its lines sum to 91.12 %",
                   "gap_pct": 8.88, "gap_kg": 0.045288, "mass_kg": 0.51, "mass_source": "given",
                   "missing_ingredients": ["Glyceryl Oleate"] + [f"x{i}" for i in range(20)],
                   "split": ["SLES 27 % solution"], "reachable_by_ranges": "yes",
                   "inci_order": ["Cocamidopropyl Betaine (no. 4) is listed before Glycerin (no. 5)"],
                   "inci_list": {"from": "found", "product": "Balea Flüssigseife"}},
    })
    recipe = check["recipe"]
    assert recipe["closes"] is False and recipe["gap_pct"] == 8.88 and recipe["gap_kg"] == 0.045288
    assert recipe["kind"] == "frame" and recipe["mass_source"] == "given"
    assert len(recipe["missing_ingredients"]) == 12 and recipe["split"] == ["SLES 27 % solution"]
    # The recipe is no longer held against the order of an INCI list: an entry that still carries that comparison
    # loses it here, as any field the check does not know.
    assert "inci_order" not in recipe and "inci_list" not in recipe
    assert "reachable_by_ranges" not in recipe
    # Not checkable is an answer of its own, kept as null; an over-full recipe keeps its negative gap.
    open_one = clean_bom_check({"recipe": {"of": "concrete", "closes": None, "gap_pct": -3.5, "kind": "guess"}})
    assert open_one == {"recipe": {"of": "concrete", "closes": None, "gap_pct": -3.5}}
    assert clean_bom_check({"recipe": {"closes": True}}) is None


def test_an_entry_without_findings_needs_a_valid_check(project):
    assert clean_entry({"question": "Bill of materials: x", "findings": [], "bom_check": {}}) is None
    assert clean_entry({"question": "Bill of materials: x", "bom_check": {"requests": [{"component": "a"}]}}) is None
    assert clean_entry({"question": "Bill of materials: x", "bom_check": "summary"}) is None
    kept = clean_entry({"question": "Bill of materials: x", "bom_check": {"summary": "nothing found"}})
    assert kept and kept["bom_check"] == {"summary": "nothing found"}


def test_the_new_fields_survive_a_bundle_restore(project):
    store = ResearchLogStore()
    store.record("bom3", [{**BOM_NO_MASS, "findings": [
        {"text": "frame: 9 kg", "sources": ["https://e.org/a"], "component": "frame", "mass_kg": 9,
         "note": "per datasheet", "cited_by_search": True, "version": "EAN 5400431601459"}]}])
    exported = store.list("bom3")
    assert exported[0]["findings"][0]["version"] == "EAN 5400431601459"
    store.replace("bom3b", exported)
    assert store.list("bom3b") == exported


def test_the_report_brief_skips_a_check_without_findings(project):
    facts = brief_facts({"web_research": [BOM_NO_MASS, ENTRY]}, "references")
    assert [e["question"] for e in facts.get("web_research", [])] == [ENTRY["question"]]


def test_research_endpoints_round_trip(client, token, project):
    r = client.post("/api/v1/provenance/research",
                    json={"database": "m3", "entries": [ENTRY]}, headers=token)
    assert r.status_code == 200 and r.json()["added"] == 1
    r = client.get("/api/v1/provenance/research", params={"database": "m3"}, headers=token)
    assert r.json()[0]["question"] == ENTRY["question"]


# --- review log --------------------------------------------------------------


def test_review_log_resolutions_and_staleness(project):
    store = ReviewLogStore()
    made = store.record_review("m4", "## Blocking\nNone.", gaps=["hotspots: not analysed"], generation=7)
    assert made["id"]
    # Resolutions attach to the latest review; recording the same finding twice keeps the later verdict.
    assert "error" in store.record_resolutions("other-model", [{"finding": "x"}])
    got = store.record_resolutions("m4", [
        {"finding": "label missing", "resolution": "fixed"},
        {"finding": "lid lacks forming steps", "resolution": "open", "reason": "below the 10 % bar"},
        {"finding": "label missing", "resolution": "rejected", "reason": "changed my mind"},
    ])
    # A review without tagged findings: the counts, and that which findings lack an outcome cannot be said.
    assert got == {"id": made["id"], "recorded": 2, "fixed": 0, "rejected": 1, "open": 1, "tagged": False}

    view = store.for_report("m4", current_generation=7)
    assert view["stale"] is False and view["resolutions_recorded"] is True
    assert [f["finding"] for f in view["open"]] == ["lid lacks forming steps"]
    assert store.for_report("m4", current_generation=8)["stale"] is True
    assert store.for_report("never-reviewed", 1) is None


TAGGED_REVIEW = """### Blocking
- [F1] Recalculate zinc coating: "1.121 m2" against 64 m2/t.
**[F2]** The frame is a residual mass.

## Should fix
1. **[F3]** Functional unit has no lifetime.
- [F4] Packaging film 0.4 kg; see also [F1] above.

**Worth a look**

**[F5]**
Tyre end-of-life is missing.
- [F3] repeated tag is not a second finding.
"""


def test_tagged_findings_are_read_from_the_start_of_a_line_in_any_markup():
    found = tagged_findings(TAGGED_REVIEW)
    assert [f["id"] for f in found] == ["F1", "F2", "F3", "F4", "F5"]
    assert found[0]["finding"].startswith("Recalculate zinc coating")
    assert found[1]["finding"] == "The frame is a residual mass."
    assert found[4]["finding"] == "Tyre end-of-life is missing."  # tag alone on its line
    assert tagged_findings("## Blocking\n- the lid, see [F2]") == []


def test_the_resolutions_answer_names_the_findings_without_an_outcome(project):
    """Eight outcomes for eleven findings used to answer with counts only — the three left over were
    invisible to the builder, who cannot read the log back."""
    store = ReviewLogStore()
    store.record_review("m9", TAGGED_REVIEW, generation=1)
    got = store.record_resolutions("m9", [
        {"id": "F1", "finding": "zinc coating area", "resolution": "fixed"},
        {"id": "[f2]", "finding": "frame residual", "resolution": "rejected", "reason": "by design"},
        {"finding": "F4: packaging film", "resolution": "open", "reason": "no data"},
        {"finding": "tyre end-of-life", "resolution": "fixed"},
        {"id": "F9", "finding": "a finding the review never made", "resolution": "fixed"},
    ])
    assert got["findings"] == 5
    assert [f["id"] for f in got["no_outcome_yet"]] == ["F3", "F5"]
    assert got["no_outcome_yet"][0]["finding"].startswith("Functional unit has no lifetime")
    assert got["without_id"] == 1 and got["unknown_ids"] == ["F9"]
    # The same id recorded again replaces the earlier outcome, whatever the words.
    again = store.record_resolutions("m9", [
        {"id": "F3", "finding": "lifetime of the barrow", "resolution": "open", "reason": "user decides"},
        {"id": "5", "finding": "tyres", "resolution": "fixed"},
        {"id": "F1", "finding": "zinc coating per m2", "resolution": "fixed"},
    ])
    assert again["no_outcome_yet"] == [] and again["recorded"] == 7
    # The ids number one review's findings; a report has no use for them.
    assert all("id" not in r for r in store.for_report("m9", 1)["open"])


def test_an_outcome_recorded_again_with_its_id_replaces_the_one_without(project):
    """The answer asks for exactly this; the stale entry must not stay behind for the report."""
    store = ReviewLogStore()
    store.record_review("m10", TAGGED_REVIEW, generation=1)
    store.record_resolutions("m10", [{"finding": "Missing lifetime", "resolution": "open"}])
    got = store.record_resolutions("m10", [{"id": "F3", "finding": "missing  lifetime", "resolution": "fixed"}])
    assert got["recorded"] == 1 and got["fixed"] == 1 and got["open"] == 0 and "without_id" not in got
    # And the other way round: the same words without an id keep the id already on record.
    store.record_resolutions("m10", [{"finding": "Missing lifetime", "resolution": "rejected", "reason": "x"}])
    assert store.latest("m10")["resolutions"] == [
        {"finding": "Missing lifetime", "resolution": "rejected", "reason": "x", "id": "F3"}
    ]
    # Two findings answered in the same words stay two outcomes.
    got = store.record_resolutions("m10", [
        {"id": "F1", "finding": "see above", "resolution": "fixed"},
        {"id": "F2", "finding": "see above", "resolution": "fixed"},
    ])
    assert got["recorded"] == 3


def test_review_endpoints_stamp_the_generation(client, token, project):
    r = client.post("/api/v1/provenance/review",
                    json={"database": "m5", "review": "## Should fix\n- a point"}, headers=token)
    assert r.status_code == 200 and r.json()["id"]
    r = client.get("/api/v1/provenance/review", params={"database": "m5"}, headers=token)
    entry = r.json()[-1]
    assert entry["generation"] is not None  # stamped server-side, never by the caller
    r = client.post("/api/v1/provenance/review/resolutions",
                    json={"database": "m5", "resolutions": [{"finding": "a point", "resolution": "open"}]},
                    headers=token)
    assert r.json()["open"] == 1


def test_review_log_keeps_the_chat_and_marks_each_entry_stale_or_not(project):
    """A re-review in the same chat is shown the previous one; the chat id is how the tool finds it."""
    store = ReviewLogStore()
    store.record_review("m6", "Should fix: the lid.", generation=3, chat="a1b2c3d4e5f6", partial=True)
    store.record_review("m6", "Blocking: none.", generation=5)
    first, second = store.history("m6", current_generation=5)
    assert first["chat"] == "a1b2c3d4e5f6" and first["stale"] is True and first["partial"] is True
    assert "chat" not in second and "partial" not in second and second["stale"] is False
    assert all(r["stale"] is None for r in store.history("m6"))


def test_a_review_from_an_earlier_backend_session_is_neither_stale_nor_fresh(project):
    """The generation counter restarts with the backend: an equal number then proves nothing."""
    store = ReviewLogStore()
    store.record_review("m8", "Should fix: the lid.", generation=4)
    stored = store.list("m8")
    stored[0]["session"] = "an-older-run"
    store.restore_database("m8", stored)
    assert store.history("m8", current_generation=4)[0]["stale"] is None


def test_review_endpoint_records_the_chat(client, token, project):
    client.post("/api/v1/provenance/review",
                json={"database": "m7", "review": "Should fix: a point", "chat": "c0ffee"}, headers=token)
    entry = client.get("/api/v1/provenance/review", params={"database": "m7"}, headers=token).json()[-1]
    assert entry["chat"] == "c0ffee"
    assert entry["stale"] is False  # nothing was edited between the review and the read


# --- what a gate reads -------------------------------------------------------

FP = "a" * 64


def test_a_review_that_found_nothing_says_so_and_prose_is_no_clean_review():
    """"No findings parsed" used to look like "no issues": only the explicit line is a clean review."""
    clean = review_findings("Blocking: none\nShould fix: none\nWorth a look: none\n[F0] No findings.")
    assert clean == {"findings": [], "tagged": True, "no_findings": True}
    prose = review_findings("Blocking: none.\nThe model looks plausible overall.")
    assert prose == {"findings": [], "tagged": False, "no_findings": False}
    # The line beside a tagged finding is no clean review, and [F0] is never a finding of its own.
    mixed = review_findings("## Blocking\n- [F0] No findings.\n## Should fix\n- [F1] The lid mass.")
    assert mixed["tagged"] is True and mixed["no_findings"] is False
    assert [f["id"] for f in mixed["findings"]] == ["F1"]
    assert [f["id"] for f in tagged_findings(TAGGED_REVIEW)] == ["F1", "F2", "F3", "F4", "F5"]


def test_a_review_is_stored_with_its_findings_its_completeness_and_the_state_it_saw(project):
    store = ReviewLogStore()
    store.record_review("g1", TAGGED_REVIEW, gaps=["hotspots: not analysed"], generation=1,
                        model_fingerprint=FP, fp_schema=1, complete=True)
    entry = store.latest("g1")
    # A named gap outweighs the caller's word that the dossier was whole.
    assert entry["complete"] is False and entry["gaps"] == ["hotspots: not analysed"]
    assert entry["model_fingerprint"] == FP and entry["fp_schema"] == 1
    assert entry["tagged"] is True and entry["no_findings"] is False and len(entry["findings"]) == 5
    # Without a hash the entry says so, and no schema stands without one.
    store.record_review("g1", "[F0] No findings.", generation=2, fp_schema=1)
    entry = store.latest("g1")
    assert entry["complete"] is True and entry["model_fingerprint"] is None and entry["fp_schema"] is None
    assert entry["no_findings"] is True and entry["findings"] == []
    # Findings past the stored text's cap are still on record.
    long = "x" * 13_000 + "\n[F1] A finding the cap cut off."
    store.record_review("g1", long, generation=3)
    assert [f["id"] for f in store.latest("g1")["findings"]] == ["F1"]


def test_the_evidence_names_every_finding_still_unresolved(client, token, project):
    r = client.get("/api/v1/provenance/review/g2/evidence", headers=token)
    assert r.status_code == 200 and r.json() is None  # no review on record
    # A part shortened to fit is named but not missing: the dossier still counts as complete.
    client.post("/api/v1/provenance/review", headers=token, json={
        "database": "g2", "review": TAGGED_REVIEW, "gaps": [], "cuts": ["hotspots: cut at 8,000 characters"],
        "complete": True, "model_fingerprint": FP, "fp_schema": 1,
    })
    client.post("/api/v1/provenance/review/resolutions", headers=token, json={"database": "g2", "resolutions": [
        {"id": "F1", "finding": "zinc coating area", "resolution": "fixed"},
        {"id": "F2", "finding": "frame residual", "resolution": "open"},
        {"id": "F3", "finding": "lifetime", "resolution": "open", "reason": "the user decides"},
        {"id": "F4", "finding": "packaging", "resolution": "rejected", "reason": "below 1 %"},
    ]})
    ev = client.get("/api/v1/provenance/review/g2/evidence", headers=token).json()
    assert ev["model_fingerprint"] == FP and ev["fp_schema"] == 1 and ev["reviewed_at"]
    assert ev["complete"] is True and ev["gaps"] == [] and ev["partial"] is False
    assert ev["cuts"] == ["hotspots: cut at 8,000 characters"]
    assert ev["tagged"] is True and ev["no_findings"] is False
    assert ev["findings"][0] == {"id": "F1", "finding": ev["findings"][0]["finding"],
                                 "grade": "blocking", "resolution": "fixed", "reason": None}
    assert ev["findings"][4]["resolution"] is None
    # Open without a reason and no outcome at all are unresolved; open with its reason is settled.
    assert ev["unresolved"] == ["F2", "F5"]


def test_the_evidence_reads_the_latest_review_and_an_older_entry_as_unproven(project):
    store = ReviewLogStore()
    store.record_review("g3", "[F0] No findings.", generation=1, model_fingerprint=FP, fp_schema=1)
    store.record_review("g3", "Blocking: none.", generation=2, model_fingerprint=FP, fp_schema=1)
    ev = gate_evidence("g3")
    assert ev["tagged"] is False and ev["no_findings"] is False and ev["unresolved"] == []
    # An entry written before findings and completeness were recorded: parsed from its text, never whole.
    stored = store.list("g3")
    for key in ("findings", "tagged", "no_findings", "complete", "model_fingerprint", "fp_schema"):
        stored[-1].pop(key)
    stored[-1]["review"] = "[F0] No findings."
    store.restore_database("g3", stored)
    ev = gate_evidence("g3")
    assert ev["no_findings"] is True and ev["complete"] is False and ev["model_fingerprint"] is None
    assert gate_evidence("never-reviewed") is None


# --- what the report makes of them -------------------------------------------


def test_a_figure_the_user_confirms_is_marked_so_without_its_page_turning_backed(project):
    store = ResearchLogStore()
    q = "Bill of materials: barrow"
    store.record("m", [{"question": q, "findings": [
        {"text": "frame: 6.4 kg", "sources": [], "unsourced": True, "origin": "assistant",
         "component": "frame", "mass_kg": 6.4},
        {"text": "tub: 11 kg", "sources": ["https://x.example/tub"], "cited_by_search": False, "origin": "assistant",
         "component": "tub", "mass_kg": 11},
    ]}])
    store.record("m", [{"question": q, "findings": [
        {"text": "frame: 6.4 kg", "sources": [], "origin": "user", "component": "frame", "mass_kg": 6.4},
        {"text": "tub: 11 kg", "sources": ["https://x.example/tub"], "origin": "user", "component": "tub", "mass_kg": 11},
    ]}])
    rows = {f["text"]: f for e in store.list("m") for f in e["findings"]}
    assert len(rows) == 2
    assert rows["frame: 6.4 kg"]["origin"] == "user" and "unsourced" not in rows["frame: 6.4 kg"]
    # The confirmation is the user's; it does not make the page one a lookup returned.
    assert rows["tub: 11 kg"]["origin"] == "user" and rows["tub: 11 kg"]["cited_by_search"] is False
    # A later assistant repeat does not take the user's word back.
    store.record("m", [{"question": q, "findings": [
        {"text": "frame: 6.4 kg", "sources": [], "unsourced": True, "origin": "assistant"}]}])
    assert {f["text"]: f for e in store.list("m") for f in e["findings"]}["frame: 6.4 kg"]["origin"] == "user"


def test_a_figure_given_to_a_bill_of_materials_is_no_quotation_and_an_unbacked_page_no_bibliography_entry(project):
    data = {"web_research": [{"question": "Bill of materials: shelf", "findings": [
        {"text": "boards: 5.76 kg", "sources": ["https://praxis.example/b"], "cited_by_search": False,
         "origin": "assistant"},
        {"text": "beams: 2.6 kg", "sources": ["https://shop.example/beam"], "cited_by_search": True,
         "origin": "assistant"},
        {"text": "feet: 0.04 kg", "sources": ["https://shop.example/feet"], "cited_by_search": True},
    ]}]}
    assert research_text(data) == "feet: 0.04 kg"
    assert [u for u, _ in researched_sources(data)] == ["https://shop.example/beam", "https://shop.example/feet"]
    # A given figure's page whose status is unknown (a provider that names no pages) is no consulted source either.
    unknown = {"web_research": [{"question": "Bill of materials: shelf", "findings": [
        {"text": "boards: 5.76 kg", "sources": ["https://praxis.example/b"], "origin": "assistant"}]}]}
    assert researched_sources(unknown) == []


def test_a_page_opened_since_turns_a_logged_part_backed_and_never_the_other_way(project):
    store = ResearchLogStore()
    q = "Bill of materials: shelf"
    part = {"text": "boards: 5.76 kg", "sources": ["https://praxis.example/b"], "origin": "assistant",
            "component": "boards", "mass_kg": 5.76}
    store.record("m", [{"question": q, "findings": [part | {"cited_by_search": False}]}])
    store.record("m", [{"question": q, "findings": [part | {"cited_by_search": True}]}])
    rows = [f for e in store.list("m") for f in e["findings"]]
    assert len(rows) == 1 and rows[0]["cited_by_search"] is True
    store.record("m", [{"question": q, "findings": [part | {"cited_by_search": False}]}])
    assert [f for e in store.list("m") for f in e["findings"]][0]["cited_by_search"] is True
    # Another page backed says nothing about this one.
    store.record("m", [{"question": q, "findings": [
        {"text": "beams: 2 kg", "sources": ["https://a.example"], "cited_by_search": False, "origin": "assistant"}]}])
    store.record("m", [{"question": q, "findings": [
        {"text": "beams: 2 kg", "sources": ["https://b.example"], "cited_by_search": True, "origin": "assistant"}]}])
    beams = [f for e in store.list("m") for f in e["findings"] if f["text"] == "beams: 2 kg"]
    assert beams[0]["cited_by_search"] is False


def test_researched_sources_dedupe_against_cited(project):
    data = {"web_research": [ENTRY | {"asked": "2026-08-15T00:00:00Z"}]}
    assert researched_sources(data) == [("https://example.org/jar", ENTRY["question"])]
    # A URL a note already cites is one source, not two rows.
    assert researched_sources(data, exclude={"https://example.org/jar"}) == []


def test_the_limitations_chapter_prints_the_open_findings_and_not_the_bookkeeping(project):
    """V253: what is still open is a statement about the STUDY and belongs here. When it was reviewed,
    how many were closed and whether the model moved since is bookkeeping about the tooling — three
    sentences about the software in the chapter a critical reader checks first."""
    data = {
        "study": {"critical_review": "internal second review"},
        "subjects": [],
        "review": {
            "created": "2026-08-15T10:00:00Z",
            "stale": True,
            "open": [{"finding": "lid lacks forming steps", "reason": "below the 10 % bar"}],
            "rejected": [],
            "fixed": 2,
            "resolutions_recorded": True,
        },
    }
    blocks = limitations_blocks(data, "en", "Limitations")
    text = " ".join(str(b) for b in blocks)
    assert "lid lacks forming steps — below the 10 % bar" in text
    assert "Open findings" in text
    # …and nothing about the run that produced them.
    for gone in ("internal model review", "was carried out on", "2 were fixed", "modified since"):
        assert gone not in text, gone


def test_brief_facts_carry_what_the_prompts_promise(project):
    """The drift this closes: prompts told the writer to read checks/trade_offs/notes it never got."""
    data = {
        "study": {"goal": "g"},
        "results": [{"method_label": "IPCC", "score": 1.0}],
        "checks": {"sensitivity": [{"spread_percent": 3.1}]},
        "trade_offs": [{"method_label": "IPCC", "highest": "Variant B"}],
        "foreground": [{"name": "P", "description": "x" * 900}],
        "parameters": [{"name": "n_cycles", "amount": 12, "description": "GVM estimate"}],
        "scenarios": [{"name": "few cycles", "description": "5 instead of 12"}],
        "contributions": [{"index": 0, "method_label": "IPCC", "groups": [{"key": "use"}] * 12}],
        "web_research": [ENTRY],
        "review": {"created": "2026-08-15", "open": []},
    }
    facts = brief_facts(data)
    assert facts["checks"] == data["checks"]
    assert facts["trade_offs"] == data["trade_offs"]
    assert facts["parameters"][0]["description"] == "GVM estimate"
    assert facts["scenarios"][0]["name"] == "few cycles"
    assert len(facts["foreground"][0]["description"]) == 700  # capped, ellipsis included
    assert len(facts["contributions"][0]["groups"]) == 8
    assert facts["web_research"][0]["findings"][0]["sources"] == ["https://example.org/jar"]
    assert facts["review"]["created"] == "2026-08-15"

    brief = build_brief({"id": "s1", "kind": "prose"}, {"lang": "en"}, data)
    # In the brief, as the document prints them (V460): 3.1 is shown as "3.1".
    assert brief["facts"]["checks"] == {"sensitivity": [{"spread_percent": "3.1"}]}
    # The logs are writer context, never placeholder material — their indices renumber.
    assert not [p for p in placeholder_paths(data) if p.startswith(("web_research", "review"))]
