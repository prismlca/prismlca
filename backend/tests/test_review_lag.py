"""The in-app assistant's structural changes to a model since its latest review (engine/review_lag.py).

The chat's health check turns this count into "a review is due" (frontend ``ai/tools/groups/reviewDue.ts``), so
what counts decides when a paid review is asked for: a build by the chat counts, value edits do not, the user's
own edits and an external client's do not, and only what came after the latest review counts once there is one.
"""
from __future__ import annotations

from prism_lca.engine import review_lag as lag_module

MCP = {"X-Prism-Client": "claude-code via PrismLCA bridge 2.1.300"}


def _post(client, headers, path, body) -> dict:
    r = client.post(path, json=body, headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _model(client, token, name) -> None:
    _post(client, token, "/api/v1/databases/foreground", {"name": name})


def _process(client, headers, db, name, source="ai") -> str:
    body = {"database": db, "name": name, "unit": "kg", "source": source}
    return _post(client, headers, "/api/v1/model/activities", body)["activity"]["code"]


def _link(client, headers, db, a, b, source="ai") -> str:
    body = {"activity_database": db, "activity_code": a, "input_database": db, "input_code": b, "amount": 1.0,
            "source": source}
    return _post(client, headers, "/api/v1/model/exchanges", body)["exchange"]["uid"]


def _lag(client, token, db) -> dict:
    r = client.get("/api/v1/provenance/review/lag", params={"database": db}, headers=token)
    assert r.status_code == 200, r.text
    return r.json()


def _review(client, token, db) -> None:
    _post(client, token, "/api/v1/provenance/review", {"database": db, "review": "## Blocking\n- None."})


def test_the_chats_structural_changes_count_and_nothing_else(client, token, project):
    del project
    _model(client, token, "Built")
    a, b, c = (_process(client, token, "Built", n) for n in ("A", "B", "C"))
    uid = _link(client, token, "Built", a, b)
    _post(client, token, "/api/v1/model/exchanges/remove",
          {"activity_database": "Built", "activity_code": a, "uid": uid, "source": "ai"})
    _post(client, token, "/api/v1/model/activities/delete", {"database": "Built", "code": c, "source": "ai"})
    # Not structural: a parameter.
    _post(client, token, "/api/v1/params", {"database": "Built", "name": "p", "amount": 1.0, "source": "ai"})
    # Not the chat's: the user's own process, and one an external client added.
    _process(client, token, "Built", "Mine", source="user")
    _process(client, {**token, **MCP}, "Built", "Theirs")

    assert _lag(client, token, "Built") == {"reviews": 0, "latest": None, "structural_changes": 6}


def test_only_what_came_after_the_latest_review_counts(client, token, project, monkeypatch):
    del project
    _model(client, token, "Reviewed")
    a, b = (_process(client, token, "Reviewed", n) for n in ("A", "B"))
    _link(client, token, "Reviewed", a, b)
    _review(client, token, "Reviewed")
    out = _lag(client, token, "Reviewed")
    # Built in the same second as the review or before it: none of it is a change the review missed.
    assert out["reviews"] == 1 and out["latest"] and out["structural_changes"] == 0

    def reviewed_at(created):
        return lambda self, database: [{"id": "r", "created": created}] if database == "Reviewed" else []

    monkeypatch.setattr(lag_module.ReviewLogStore, "list", reviewed_at("2000-01-01T00:00:00Z"))
    assert _lag(client, token, "Reviewed")["structural_changes"] == 3
    monkeypatch.setattr(lag_module.ReviewLogStore, "list", reviewed_at("2099-01-01T00:00:00Z"))
    assert _lag(client, token, "Reviewed")["structural_changes"] == 0


def test_a_renamed_model_keeps_its_build_and_a_copy_source_gets_none(client, token, project):
    del project
    _model(client, token, "Before")
    a, b = (_process(client, token, "Before", n) for n in ("A", "B"))
    _link(client, token, "Before", a, b)
    r = client.post("/api/v1/databases/foreground/rename", json={"database": "Before", "name": "After"},
                    headers=token)
    assert r.status_code == 200, r.text
    assert _lag(client, token, "After")["structural_changes"] == 3
    # A model that was only the source of a copy has changed nothing itself.
    _model(client, token, "Target")
    lag_module.audit_store.append({
        "index": lag_module.audit_store.next_index(), "timestamp": "2099-01-01T18:00:00+00:00",
        "source": "ai", "action": "create_activity", "summary": "Copy 'A' from After into Target",
        "database": "Target", "related": "After",
    })
    assert _lag(client, token, "After")["structural_changes"] == 3
    assert _lag(client, token, "Target")["structural_changes"] == 1


def test_a_stamp_without_a_zone_or_unreadable_is_left_out():
    assert lag_module._moment("2026-11-20T18:00:00Z") is not None
    assert lag_module._moment("2026-11-20T18:00:00.123456+00:00") is not None
    assert lag_module._moment("2026-11-20T18:00:00") is None
    assert lag_module._moment("yesterday") is None
    assert lag_module._moment(None) is None
