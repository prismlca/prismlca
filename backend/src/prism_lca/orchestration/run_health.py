"""How a run is going, read from its records: the gate failures that keep coming back, the questions many
products ask, where the money went — and whether a rule says the run should pause.

The rules that pause a run on what its records show (the board's "Batch health", and the scheduler asks
after every task):

- ``family_red``: more than three of the first ten products of a family that came to an end did so red
  (``needs_attention`` or ``failed``) — the family's briefing or profile is likely wrong, and every further
  product would pay to find out again;
- ``same_gate``: the last five gate failures of the run, since it last resumed, are the same gate with the
  same message — something every worker runs into, not a product's own trouble.

A person who resumes after such a pause has seen it: the family stays acknowledged for the run, and the
gate count starts again from the resume. The budget and provider rules live with the scheduler, which sees
the spend and the provider as they happen.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from prism_lca.orchestration import ledger, store

#: Ends a task can come to; red among them are the ones a person has to look at.
ENDED = ("finished", "needs_attention", "failed", "taken_over", "cancelled")
RED = ("needs_attention", "failed")
FAMILY_FIRST, FAMILY_RED = 10, 3
SAME_GATE = 5
NO_FAMILY = "(no family)"


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def _settings(conn: sqlite3.Connection, run_id: str) -> dict:
    row = conn.execute("SELECT settings FROM run WHERE id = ?", (run_id,)).fetchone()
    return (_load(row["settings"]) if row else None) or {}


def _last_resume(conn: sqlite3.Connection, run_id: str) -> int:
    row = conn.execute("SELECT MAX(id) FROM event WHERE run_id = ? AND kind = 'running'", (run_id,)).fetchone()
    return int(row[0] or 0)


def _families(conn: sqlite3.Connection, run_id: str) -> dict[str, list[str]]:
    """Per family, the states of the run's ended tasks in the order they ended. The family is the one the run
    was planned with (pilots.py ``assign``), so a product moved to another family during the run still counts
    where it was built. A task that has none (one that maintains or recomputes a model, or one of a run from
    before the pilot wave) counts under its product's family."""
    out: dict[str, list[str]] = {}
    for r in conn.execute(
        "SELECT t.state, COALESCE(t.family_key, p.family_key) AS family_key FROM task t "
        "JOIN product p ON p.id = t.product_id "
        f"WHERE t.run_id = ? AND t.state IN ({','.join('?' * len(ENDED))}) ORDER BY t.updated_at, t.sort",
        (run_id, *ENDED),
    ):
        out.setdefault(r["family_key"] or NO_FAMILY, []).append(r["state"])
    return out


def _gate_failures(conn: sqlite3.Connection, run_id: str, since: int = 0) -> list[tuple[str, str]]:
    """The run's gate failures since event ``since``, oldest first: (gate, message) of each first failure."""
    out = []
    for r in conn.execute(
        "SELECT detail FROM event WHERE run_id = ? AND kind = 'gate_failed' AND id > ? ORDER BY id", (run_id, since)
    ):
        report = _load(r["detail"]) or {}
        gate = next((g.get("gate", "") for g in report.get("gates") or [] if not g.get("ok")), "")
        out.append((str(gate), str(report.get("first") or "")))
    return out


def verdict(conn: sqlite3.Connection, run_id: str) -> dict | None:
    """The rule that says the run should pause now, with its reason, or None."""
    seen = set(_settings(conn, run_id).get("acknowledged") or [])
    for family, states in _families(conn, run_id).items():
        first = states[:FAMILY_FIRST]
        red = sum(1 for s in first if s in RED)
        if red > FAMILY_RED and f"family_red:{family}" not in seen:
            return {
                "rule": "family_red",
                "key": f"family_red:{family}",
                "note": f"{red} of the first {len(first)} products of the family “{family}” need attention: "
                "look at them before the run builds more of that family.",
            }
    recent = _gate_failures(conn, run_id, _last_resume(conn, run_id))[-SAME_GATE:]
    if len(recent) == SAME_GATE and len(set(recent)) == 1:
        gate, message = recent[0]
        return {
            "rule": "same_gate",
            "key": f"same_gate:{gate}",
            "note": f"The gate “{gate}” failed {SAME_GATE} times in a row with the same message: {message[:300]}",
        }
    return None


def acknowledge(conn: sqlite3.Connection, run_id: str) -> None:
    """A person resumes the run: the verdict it paused for is seen, and does not pause it again."""
    found = verdict(conn, run_id)
    if not found or not found["key"].startswith("family_red:"):
        return
    settings = _settings(conn, run_id)
    settings["acknowledged"] = sorted({*(settings.get("acknowledged") or []), found["key"]})
    conn.execute("UPDATE run SET settings = ? WHERE id = ?", (json.dumps(settings, ensure_ascii=False), run_id))


def health(run_id: str) -> dict:
    """The board's "Batch health" of a run: counts, repeated gate failures, frequent questions, spend per
    leg, and the verdict of the rules above."""
    with store.reading() as conn:
        if conn is None or conn.execute("SELECT 1 FROM run WHERE id = ?", (run_id,)).fetchone() is None:
            from prism_lca.errors import PrismError

            raise PrismError("No run with this id in this workspace.", code="orchestration_not_found",
                             status_code=404)
        counts = {r["state"]: r["n"] for r in conn.execute(
            "SELECT state, COUNT(*) AS n FROM task WHERE run_id = ? GROUP BY state", (run_id,))}
        failures: dict[tuple[str, str], int] = {}
        for item in _gate_failures(conn, run_id):
            failures[item] = failures.get(item, 0) + 1
        questions = [
            {"question": r["question"], "products": r["n"]}
            for r in conn.execute(
                "SELECT d.question, COUNT(DISTINCT d.task_id) AS n FROM decision_need d JOIN task t ON t.id = d.task_id "
                "WHERE t.run_id = ? AND d.state = 'open' GROUP BY lower(trim(d.question)) ORDER BY n DESC LIMIT 5",
                (run_id,),
            )
        ]
        legs = ledger.by_leg(conn, run_id)
        pause = verdict(conn, run_id)
    top = sorted(failures.items(), key=lambda kv: -kv[1])[:5]
    return {
        "counts": counts,
        "gate_failures": [{"gate": g, "message": m, "times": n} for (g, m), n in top],
        "decisions": questions,
        "legs": legs,
        "pause": pause,
    }
