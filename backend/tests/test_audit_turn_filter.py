"""GET /api/v1/model/audit?turn=… — the whole record of one assistant turn.

A run that picks up an interrupted turn reads what that turn already did. So the filter keeps every entry
of the turn, however many, in the order they happened, and none of another turn; without it the route
answers as before (the newest ``limit``). A malformed turn id is refused, not matched against nothing.
"""
from __future__ import annotations

import uuid

from prism_lca.engine import audit_store
from prism_lca.engine._store import now_iso
from prism_lca.engine.commands import AuditEntry


def _model(client, token) -> str:
    name = "turns-" + uuid.uuid4().hex[:8]
    r = client.post("/api/v1/databases/foreground", json={"name": name}, headers=token)
    assert r.status_code == 200, r.text
    return name


def _set_param(client, token, database: str, name: str, turn: str | None = None) -> None:
    headers = {**token, **({"X-Prism-Turn": turn} if turn else {})}
    body = {"database": database, "name": name, "amount": 1.0, "source": "ai"}
    r = client.post("/api/v1/params", json=body, headers=headers)
    assert r.status_code == 200, r.text


def _audit(client, token, query: str):
    return client.get(f"/api/v1/model/audit?{query}", headers=token)


def test_one_turn_comes_back_whole_and_alone(client, token, project):
    db = _model(client, token)
    _set_param(client, token, db, "x", turn="turn-a")
    _set_param(client, token, db, "y", turn="turn-b")
    _set_param(client, token, db, "z")
    # More of turn A than the default limit of 200, written the way the bus writes a line.
    for i in range(205):
        audit_store.append(
            AuditEntry(
                index=audit_store.next_index(), timestamp=now_iso(), source="ai", action="set_param",
                summary=f"step {i}", database=db, turn="turn-a",
            ).model_dump(exclude_none=True)
        )
    _set_param(client, token, db, "w", turn="turn-b")

    r = _audit(client, token, "turn=turn-a")
    assert r.status_code == 200, r.text
    a = r.json()
    assert isinstance(a, list)
    assert len(a) == 206
    assert {e["turn"] for e in a} == {"turn-a"}
    assert [e["index"] for e in a] == sorted(e["index"] for e in a)
    assert a[0]["summary"] != "step 0"  # the real command came first, and is not cut off
    assert a[-1]["summary"] == "step 204"

    b = _audit(client, token, "turn=turn-b").json()
    assert len(b) == 2 and {e["turn"] for e in b} == {"turn-b"}

    # Narrowed to the model as well: the same entries, all of them attributed to it.
    assert _audit(client, token, f"turn=turn-a&database={db}").json() == a
    assert _audit(client, token, "turn=turn-c").json() == []

    # Without a turn, the route answers as it did: the newest 200 of everything.
    everything = _audit(client, token, "").json()
    assert len(everything) == 200
    assert everything[-1]["turn"] == "turn-b"


def test_a_malformed_turn_is_refused(client, token, project):
    r = _audit(client, token, "turn=not%20a%20turn")
    assert r.status_code == 422, r.text
    assert r.json()["error"]["code"] == "invalid_turn"
    assert _audit(client, token, "turn=").status_code == 422
