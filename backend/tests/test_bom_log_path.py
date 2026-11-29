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
