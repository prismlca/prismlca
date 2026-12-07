from __future__ import annotations

import uuid

import pytest

from prism_lca.engine import guardrails
from prism_lca.engine.bootstrap import get_bd
from prism_lca.errors import PrismError


def test_foreground_is_writable(client, token, project):
    dbname = "fg-" + uuid.uuid4().hex[:6]
    r = client.post("/api/v1/databases/foreground", json={"name": dbname}, headers=token)
    assert r.status_code == 200, r.text
    info = r.json()
    assert info["read_only"] is False
    assert info["kind"] == "foreground"

    listed = {d["name"]: d for d in client.get("/api/v1/databases", headers=token).json()}
    assert dbname in listed
    assert listed[dbname]["read_only"] is False


def test_readonly_guardrail_blocks_writes(client, token, project):
    # A background database in the active project is read-only and cannot be written.
    bd = get_bd()
    bgname = "bg-" + uuid.uuid4().hex[:6]
    bd.Database(bgname).register()
    guardrails.set_read_only(bgname, True)

    assert guardrails.is_read_only(bgname) is True
    with pytest.raises(PrismError):
        guardrails.assert_writable(bgname)

    listed = {d["name"]: d for d in client.get("/api/v1/databases", headers=token).json()}
    assert listed[bgname]["read_only"] is True


def test_the_list_counts_each_databases_processes(client, token, project):
    """One query counts every database (a workspace of ten thousand models listed in over a second when each was
    counted on its own); the numbers are what each database holds, an empty one included."""
    bd = get_bd()
    full, empty = "fg-" + uuid.uuid4().hex[:6], "fg-" + uuid.uuid4().hex[:6]
    bd.Database(full).write({
        (full, code): {"name": code, "unit": "kg", "exchanges": [{"input": (full, code), "amount": 1,
                                                                   "type": "production"}]}
        for code in ("a", "b", "c")
    })
    bd.Database(empty).register()
    listed = {d["name"]: d["node_count"] for d in client.get("/api/v1/databases", headers=token).json()}
    assert listed[full] == 3 and listed[empty] == 0
    assert listed == {name: len(bd.Database(name)) for name in bd.databases}
