"""The largest bill-of-materials call, its backend half: the research log entry the frontend builds for it
(``fixtures/research_log/largest_bom_call.json``, kept current by ``bomLogPath.test.ts``) recorded by the research log
and listed by the health check. Every mass the call counted has to arrive — the frontend's test reads the same entry
back through the review dossier, which is why the log must keep it exactly as it came.
"""
import json
from pathlib import Path

from prism_lca.engine import health_bom
from prism_lca.engine.research_log import MAX_FINDINGS, ResearchLogStore

FIXTURE = Path(__file__).parent / "fixtures" / "research_log" / "largest_bom_call.json"


def _counted(findings: list[dict]) -> list[dict]:
    return [f for f in findings if f.get("component") and isinstance(f.get("mass_kg"), (int, float))]


def _rows(message: str) -> list[str]:
    return [line for line in message.split("\n") if line.startswith("- ")]


def test_the_log_keeps_every_finding_of_the_largest_call_as_it_came(project):
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    assert len(_counted(raw["findings"])) == 100 and len(raw["findings"]) <= MAX_FINDINGS
    store = ResearchLogStore()
    assert store.record("largest", [raw])["added"] == 1
    [stored] = store.list("largest")
    # Nothing cut, nothing shortened: the dossier's half of the test reads the entry as the frontend built it.
    assert stored["findings"] == raw["findings"]


def test_the_health_check_lists_every_counted_mass_of_the_largest_call(project):
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    earlier = {
        "question": raw["question"],
        "findings": [
            {"text": f"Earlier part {i}: {1 + i} kg", "sources": [f"https://old.example/{i}"],
             "component": f"Earlier part {i}", "mass_kg": 1 + i}
            for i in range(25)
        ],
    }
    store = ResearchLogStore()
    store.record("largest-health", [earlier])
    store.record("largest-health", [raw])
    record = health_bom.research_on_record("largest-health", [])
    assert record is not None and record.parts == 125
    rows = _rows(record.message)
    assert len(rows) == health_bom.MAX_ROWS + health_bom.SHORT_ROWS
    for finding in _counted(raw["findings"]):
        mass = f"{finding['mass_kg']:g} kg"
        assert any(finding["component"][:40] in row and mass in row for row in rows), finding["text"]
    # The newest rows whole, with their sources; the earlier call's oldest five counted.
    assert "(5 earlier part masses are on record and not listed here; the 120 most recent follow.)" in record.message
    last = _counted(raw["findings"])[-1]
    assert f" — {health_bom._source_id(last['sources'][0])}" in rows[-1]


#: Another product's call between the two of the largest one — 25 parts, as the dossier's half of the test has it too.
BENCH = {
    "question": "Bill of materials: garden bench",
    "findings": [
        {"text": f"Bench part {i + 1} (steel): {1 + i} kg", "sources": [f"https://bench.example/p{i}"],
         "source_class": "media", "component": f"Bench part {i + 1}", "mass_kg": 1 + i}
        for i in range(25)
    ],
    "bom_check": {"summary": "Checked against the given total of 325 kg: 325 kg"},
}


def test_the_largest_call_made_again_holds_every_mass_it_found_again(project):
    """The largest call, another product's call, and the largest call again finding every part again. The log keeps
    each part once — in the latest call's entry, as the call gave it — which is the order both readers rank by: the
    health check prints the newest rows whole, the review dossier (bomLogPath.test.ts reads this same shape) never
    only counts the newest call's masses. Left in the first entry, they would be the first to be cut."""
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    store = ResearchLogStore()
    for call in (raw, BENCH, raw):
        store.record("again", [call])
    first, bench, latest = store.list("again")
    assert first["findings"] == [] and first["bom_check"] == latest["bom_check"]
    assert bench["findings"] == BENCH["findings"]
    assert latest["findings"] == raw["findings"]
    record = health_bom.research_on_record("again", [])
    assert record is not None and record.parts == 125
    rows = _rows(record.message)
    for finding in _counted(raw["findings"]):
        mass = f"{finding['mass_kg']:g} kg"
        assert any(finding["component"][:40] in row and mass in row for row in rows), finding["text"]
    # What is counted rather than listed is the bench's oldest five; the rows printed whole are the latest call's.
    assert "(5 earlier part masses are on record and not listed here; the 120 most recent follow.)" in record.message
    whole = rows[-health_bom.MAX_ROWS:]
    assert all(" — " in row for row in whole) and not any("Bench part" in row for row in whole)


def test_a_call_that_finds_all_but_one_part_again_keeps_the_newest_masses_first(project):
    raw = json.loads(FIXTURE.read_text(encoding="utf-8"))
    counted = _counted(raw["findings"])
    new = {"text": "New part (steel): 0.5 kg", "sources": ["https://new.example/p"], "component": "New part",
           "mass_kg": 0.5}
    again = {**raw, "findings": [*counted[1:], new]}
    store = ResearchLogStore()
    for call in (raw, BENCH, again):
        store.record("all-but-one", [call])
    first, _bench, latest = store.list("all-but-one")
    assert [f["text"] for f in first["findings"]] == [counted[0]["text"]] + [
        f["text"] for f in raw["findings"] if f not in counted
    ]
    assert latest["findings"] == [*counted[1:], new]
    rows = _rows(health_bom.research_on_record("all-but-one", []).message)
    for finding in [*counted[1:], new]:
        mass = f"{finding['mass_kg']:g} kg"
        assert any(finding["component"][:40] in row and mass in row for row in rows), finding["text"]
