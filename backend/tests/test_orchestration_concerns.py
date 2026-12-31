"""What a worker wants the person deciding on its model to know: kept with its finish, shown in the review, the
scores and the export, quoted where a hardly trusted pilot holds its family — and never weighed in the priority."""
from __future__ import annotations

import base64
import csv
import io
import json

import pytest
from test_orchestration_auto_release import _begin, _take
from test_orchestration_auto_release import _start as _start_run
from test_orchestration_review import (
    API,
    SHAMPOOS,
    H,
    _build_all,
    _ok,
    _publish,
    _queue,
    _setup,
    _signals,
)

from prism_lca.engine import reservation
from prism_lca.orchestration import pilot_release, store

ODD = "The description says dye-free, the ingredient list names a dye."
TWO = [ODD, "The delivered volume of 1 l cannot fit the gross mass of 811 g."]


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _finish_as(attempt_id: str, **fields) -> None:
    """The finish of an attempt with these fields set (None: taken out), as an earlier or later worker left it."""
    with store.writing() as conn:
        for key, value in fields.items():
            if value is None:
                conn.execute("UPDATE attempt SET finish = json_remove(finish, ?) WHERE id = ?", (f"$.{key}", attempt_id))
            else:
                conn.execute("UPDATE attempt SET finish = json_set(finish, ?, json(?)) WHERE id = ?",
                             (f"$.{key}", json.dumps(value), attempt_id))


def _items(client, pid) -> dict[str, dict]:
    return {e["name"]: e for group in _queue(client, pid)["groups"].values() for e in group}


def test_concerns_reach_the_review_the_scores_and_the_export_and_leave_the_priority_alone(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:3])
    built = _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25))
    before = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"]
    _finish_as(built["Shampoo 1"]["attempt"], concerns=TWO, open_points=["Weigh a bottle."])
    _finish_as(built["Shampoo 3"]["attempt"], concerns=None, self_reason="The masses are estimates.")

    scores = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"]
    said = {name: scores[by_name[name]] for name in ("Shampoo 1", "Shampoo 2", "Shampoo 3")}
    assert said["Shampoo 1"]["concerns"] == TWO and said["Shampoo 1"]["open_points"] == ["Weigh a bottle."]
    assert said["Shampoo 2"]["concerns"] == []
    # A model from before workers named concerns: none of them, but its sentence on the score.
    assert said["Shampoo 3"]["concerns"] is None and said["Shampoo 3"]["self_reason"] == "The masses are estimates."
    for pid_, was in before.items():
        assert (scores[pid_]["priority"], scores[pid_]["light"]) == (was["priority"], was["light"])

    items = _items(client, pid)
    for name in items:
        assert items[name]["concerns"] == said[name]["concerns"]

    out = _ok(client.get(f"{API}/portfolios/{pid}/results/export", params={"format": "csv", "layout": "wide"},
                         headers=H))
    rows = {r["product_name"]: r["worker_concerns"]
            for r in csv.DictReader(io.StringIO(base64.b64decode(out["base64"]).decode("utf-8")))}
    assert rows == {"Shampoo 1": " | ".join(TWO), "Shampoo 2": "", "Shampoo 3": ""}


@pytest.mark.parametrize(("said", "quoted"), [
    ({"concerns": [ODD]}, f": {ODD}"),
    ({"concerns": []}, ""),
    ({"self_reason": "ok"}, ": ok"),
])
def test_a_hardly_trusted_pilot_holds_its_family_with_what_its_worker_said(client, project, said, quoted):
    _, _, run_id = _start_run(client, family="Shampoo")
    task = _take(client, run_id)
    _, attempt = _begin(client, task)
    _ok(client.post(f"{API}/attempts/{attempt}/finish", headers=H,
                    json={"status": "done", "summary": "built", "self_score": 30,
                          "concerns": said.get("concerns", [])}))
    if "self_reason" in said:
        _finish_as(attempt, concerns=None, self_reason=said["self_reason"])
    _ok(client.post(f"{API}/attempts/{attempt}/end", json={"outcome": "answered", "cost_usd": 0.3}, headers=H))
    _ok(client.post(f"{API}/tasks/{task['id']}/after-turn", json={"lease": task["lease"], "attempt_id": attempt},
                    headers=H))
    _publish(client, task, attempt, _signals(0.25))
    with store.reading() as conn:
        family = pilot_release.undecided(conn, run_id)["Shampoo"]
    assert [r["why"] for r in family["reasons"]] == [f"its own score is only 30 of 100{quoted}"]


def test_what_became_of_a_copied_models_concerns_reaches_the_review_and_leaves_the_priority_alone(client, project):
    pid, by_name = _setup(client, SHAMPOOS[:2])
    built = _build_all(client, pid, list(by_name.values()), lambda n: _signals(0.25, errors=2, open_findings=1, grade="blocking"))
    before = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"]
    said = [{"concern": ODD, "result": "settled", "reason": "This list names no dye."}]
    _finish_as(built["Shampoo 1"]["attempt"], copied_concerns=said)
    after = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"][by_name["Shampoo 1"]]
    assert after["copied_concerns"] == said and after["priority"] == before[by_name["Shampoo 1"]]["priority"]
    assert {n: i["copied_concerns"] for n, i in _items(client, pid).items()} == {"Shampoo 1": said, "Shampoo 2": []}


def test_a_finish_keeps_the_answers_to_the_copied_concerns(client, project):
    _, _, run_id = _start_run(client, family="Shampoo")
    task = _take(client, run_id)
    _, attempt = _begin(client, task)
    body = {"status": "done", "summary": "built", "self_score": 70}
    said = [{"concern": ODD, "result": "unanswered", "reason": ""}]
    wrong = [{**said[0], "result": "gone"}]
    assert client.post(f"{API}/attempts/{attempt}/finish", json={**body, "copied_concerns": wrong},
                       headers=H).status_code == 422
    _ok(client.post(f"{API}/attempts/{attempt}/finish", json={**body, "copied_concerns": said}, headers=H))
    with store.reading() as conn:
        kept = json.loads(conn.execute("SELECT finish FROM attempt WHERE id = ?", (attempt,)).fetchone()[0])
    assert kept["copied_concerns"] == said


def test_a_finish_takes_at_most_four_concerns(client, project):
    _, _, run_id = _start_run(client, family="Shampoo")
    task = _take(client, run_id)
    _, attempt = _begin(client, task)
    body = {"status": "done", "summary": "built", "self_score": 70}
    assert client.post(f"{API}/attempts/{attempt}/finish", json={**body, "concerns": [ODD] * 5},
                       headers=H).status_code == 422
    _ok(client.post(f"{API}/attempts/{attempt}/finish", json={**body, "concerns": [ODD] * 4}, headers=H))
