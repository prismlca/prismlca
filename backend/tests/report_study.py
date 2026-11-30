"""A small real study for the report tests that run the whole pipeline, and the calls of a client
that reads and edits its report from outside the app.

A bottle drawing electricity, compared across two scenarios of one parameter and split by location:
three variants, two indicators, a breakdown — enough for every table and chart a report prints.
"""
from __future__ import annotations

DB = "gr"
#: The name an external client's session sends with every request.
CLIENT = "Codex 0.153"


def build_study(client, token) -> dict:
    """Seed the model and create its report; returns the report as stored."""
    from prism_lca.engine.bootstrap import get_bd

    bd = get_bd()
    bd.Database("biosphere").write(
        {("biosphere", "co2"): {"name": "CO2", "type": "emission", "categories": ("air",), "unit": "kg"}}
    )
    bd.Database(DB).write(
        {
            (DB, "elec"): {
                "name": "electricity", "unit": "kWh", "reference product": "electricity", "location": "DE",
                "exchanges": [
                    {"input": (DB, "elec"), "amount": 1, "type": "production"},
                    {"input": ("biosphere", "co2"), "amount": 0.5, "type": "biosphere"},
                ],
            },
            (DB, "bottle"): {
                "name": "bottle", "unit": "unit", "reference product": "bottle", "location": "GLO",
                "exchanges": [
                    {"input": (DB, "bottle"), "amount": 1, "type": "production"},
                    {"input": (DB, "elec"), "amount": 2, "type": "technosphere"},
                    {"input": ("biosphere", "co2"), "amount": 0.1, "type": "biosphere"},
                ],
            },
        }
    )
    bd.Method(("t", "gwp")).write([(("biosphere", "co2"), 1.0)])
    bd.Method(("t", "ap")).write([(("biosphere", "co2"), 0.5)])
    client.post("/api/v1/params", json={"database": DB, "name": "mass", "amount": 2.0}, headers=token)
    for name, value in (("S1", 3.0), ("S2", 4.0)):
        client.post(
            "/api/v1/scenarios", json={"database": DB, "name": name, "overrides": {"mass": value}}, headers=token
        )
    scenarios = {
        s["name"]: s for s in client.get("/api/v1/scenarios", params={"database": DB}, headers=token).json()
    }
    return client.post(
        "/api/v1/report/create",
        json={
            "database": DB, "lang": "en", "name": "Bottle study",
            "methods": [["t", "gwp"], ["t", "ap"]],
            "aggregate_by": "geo",
            "subjects": [
                {"database": DB, "code": "bottle", "label": "Baseline"},
                {"database": DB, "code": "bottle", "scenario": scenarios["S1"]["id"], "label": "S1"},
                {"database": DB, "code": "bottle", "scenario": scenarios["S2"]["id"], "label": "S2"},
            ],
        },
        headers=token,
    ).json()


def as_client(token: dict, name: str = CLIENT) -> dict:
    return {**token, "X-Prism-Client": name}


def read(client, token, rep: dict, sec: dict, *, db: str = DB) -> dict:
    """One chapter as `report_read` returns it, with the answer's snapshot id beside it."""
    r = client.post(
        f"/api/v1/report/reading/{db}/read", json={"report": rep["id"], "chapters": [sec["id"]]}, headers=as_client(token)
    )
    assert r.status_code == 200, r.text
    return {**r.json()["chapters"][0], "snapshot_id": r.json()["snapshot_id"]}


def edit(
    client, token, rep: dict, sec: dict, seen: dict | None = None, *, who: str = CLIENT, status: int = 200, db: str = DB, **body
):
    """One `report_edit` call, anchored on `seen` (what a read returned) or on a read made now."""
    seen = seen or read(client, token, rep, sec, db=db)
    r = client.post(
        f"/api/v1/report/external/{db}/edit",
        json={
            "report": rep["id"], "chapter": sec["id"],
            "text_version": seen["text_version"], "snapshot_id": seen["snapshot_id"], **body,
        },
        headers=as_client(token, who),
    )
    assert r.status_code == status, r.text
    return r.json()


def stored(rep: dict, sec: dict, *, db: str = DB) -> dict:
    from prism_lca.engine.report_store import ReportStore

    return next(s for s in ReportStore().get(db, rep["id"])["sections"] if s["id"] == sec["id"])
