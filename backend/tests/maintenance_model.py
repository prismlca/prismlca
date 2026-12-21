"""A small model for the tests of maintenance (model index, restore, work orders): written straight into Brightway.

``fg`` holds a bottle drawing electricity (its amount driven by parameter ``b = 2*a``), a part from the writable
library ``lib`` and a plastic granulate from the read-only background ``bg``; electricity comes from ``bg`` too, in
two locations, so a work order has a supplier to replace. Every exchange carries a ``prism_uid``.
"""
from __future__ import annotations

from prism_lca.engine.bootstrap import get_bd

DB = "fg"
METHOD = ["test", "gwp"]


def post(client, token, url: str, body: dict) -> dict:
    r = client.post(url, json=body, headers=token)
    assert r.status_code == 200, r.text
    return r.json()


def with_uids(name: str) -> None:
    bd = get_bd()
    for act in bd.Database(name):
        for i, ex in enumerate(act.exchanges()):
            ex["prism_uid"] = f"{act['code']}-{i}"
            ex.save()


def _bg(code: str, name: str, location: str, unit: str, product: str, cpc: str | None, co2: float) -> tuple:
    data = {
        "name": name, "unit": unit, "reference product": product, "location": location,
        "exchanges": [
            {"input": ("bg", code), "amount": 1, "type": "production"},
            {"input": ("biosphere", "co2"), "amount": co2, "type": "biosphere"},
        ],
    }
    if cpc:
        data["classifications"] = [("CPC", cpc)]
    return ("bg", code), data


def background() -> None:
    """What the model draws on, once per workspace: the biosphere, the background ``bg`` (registered as one),
    the library ``lib`` and the method ``METHOD``."""
    bd = get_bd()
    if "biosphere" not in bd.databases:
        bd.Database("biosphere").write(
            {("biosphere", "co2"): {"name": "CO2", "type": "emission", "categories": ("air",), "unit": "kg"}}
        )
    if "bg" not in bd.databases:
        bd.Database("bg").write(dict([
            _bg("elec-de", "market for electricity, low voltage", "DE", "kilowatt hour", "electricity, low voltage",
                "17100: Electrical energy", 0.4),
            _bg("elec-fr", "market for electricity, low voltage", "FR", "kilowatt hour", "electricity, low voltage",
                "17100: Electrical energy", 0.06),
            _bg("hdpe", "market for polyethylene, high density, granulate", "GLO", "kilogram",
                "polyethylene, high density, granulate", "34711: Polyethylene", 2.0),
            _bg("glass", "market for packaging glass", "GLO", "kilogram", "packaging glass", "37191: Glass", 1.0),
        ]))
        bd.databases["bg"]["prism_background"] = {"provider": "test", "label": "bg", "version": "1"}
        bd.databases["bg"]["prism_import_complete"] = True
    if "lib" not in bd.databases:
        bd.Database("lib").write({
            ("lib", "part"): {
                "name": "part", "unit": "kilogram", "reference product": "part",
                "exchanges": [
                    {"input": ("lib", "part"), "amount": 1, "type": "production"},
                    {"input": ("bg", "hdpe"), "amount": 0.5, "type": "technosphere"},
                ],
            },
        })
        with_uids("lib")
        bd.databases["lib"]["prism_read_only"] = False
    bd.databases.flush()  # the registry marks above live in memory until written
    if tuple(METHOD) not in bd.methods:
        bd.Method(tuple(METHOD)).write([(("biosphere", "co2"), 1.0)])


def build(client, token, *, db: str = DB) -> None:
    background()
    bd = get_bd()
    bd.Database(db).write({
        (db, "fill"): {
            "name": "filling", "unit": "unit", "reference product": "filled bottle", "location": "DE",
            "exchanges": [
                {"input": (db, "fill"), "amount": 1, "type": "production", "unit": "unit"},
                {"input": ("bg", "elec-de"), "amount": 0.05, "type": "technosphere", "unit": "kilowatt hour"},
                {"input": (db, "bottle"), "amount": 1, "type": "technosphere", "unit": "unit"},
            ],
        },
        (db, "bottle"): {
            "name": "bottle", "unit": "unit", "reference product": "bottle", "location": "DE",
            "exchanges": [
                {"input": (db, "bottle"), "amount": 1, "type": "production", "unit": "unit"},
                {"input": ("bg", "elec-de"), "amount": 0.0, "type": "technosphere", "unit": "kilowatt hour"},
                {"input": ("lib", "part"), "amount": 0.2, "type": "technosphere", "unit": "kilogram"},
                {"input": ("bg", "hdpe"), "amount": 0.03, "type": "technosphere", "unit": "kilogram"},
                {"input": ("biosphere", "co2"), "amount": 0.1, "type": "biosphere", "unit": "kilogram"},
            ],
        },
    })
    with_uids(db)
    bd.databases[db]["prism_read_only"] = False
    bd.databases[db]["prism_birth"] = f"birth-{db}"
    bd.databases.flush()
    post(client, token, "/api/v1/params", {"database": db, "name": "a", "amount": 1.0})
    post(client, token, "/api/v1/params", {"database": db, "name": "b", "formula": "2*a"})
    post(client, token, "/api/v1/params/exchange-formula",
         {"activity_database": db, "activity_code": "bottle", "uid": "bottle-1", "formula": "b / 100"})
    post(client, token, "/api/v1/model/tags",
         {"database": db, "code": "bottle", "dimension": "Life-cycle phase", "value": "Production"})
