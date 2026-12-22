"""The export names the localized copies of background datasets it carries, and the file does carry them."""
from __future__ import annotations

import base64
import io
import json
import uuid
import zipfile

import pytest

from prism_lca.engine import localized_copies
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.guardrails import set_read_only


@pytest.fixture
def background(project) -> str:
    bg = "bg-" + uuid.uuid4().hex[:6]
    get_bd().Database(bg).write(
        {
            (bg, code): {
                "name": name, "unit": "kg", "reference product": product, "location": location,
                "exchanges": [
                    {"input": (bg, code), "amount": 1, "type": "production"},
                    *([{"input": (bg, "elec"), "amount": 2, "type": "technosphere"}] if code == "steel" else []),
                ],
            }
            for code, name, product, location in (
                ("elec", "electricity", "electricity", "DE"),
                ("steel", "steel production", "steel", "RER"),
            )
        }
    )
    set_read_only(bg, True)
    return bg


@pytest.fixture
def fg(client, token, background) -> str:
    name = "fg-" + uuid.uuid4().hex[:6]
    assert client.post("/api/v1/databases/foreground", json={"name": name}, headers=token).status_code == 200
    own = {"database": name, "name": "Frame", "unit": "unit"}
    assert client.post("/api/v1/model/activities", json=own, headers=token).status_code == 200
    return name


def _localize(client, token, background, fg, depth=1) -> str:
    r = client.post(
        "/api/v1/model/activities/copy",
        json={"source_database": background, "source_code": "steel", "target_database": fg, "depth": depth},
        headers=token,
    )
    assert r.status_code == 200, r.text
    return next(a.key[1] for a in get_bd().Database(fg) if a["name"] == "steel production")


def _copies(client, token, fg) -> list[dict]:
    r = client.get(f"/api/v1/bundle/localized?database={fg}", headers=token)
    assert r.status_code == 200, r.text
    return r.json()["copies"]


def test_a_localized_copy_is_named_and_its_inventory_is_in_the_file(client, token, background, fg):
    assert _copies(client, token, fg) == []
    code = _localize(client, token, background, fg)
    [copy] = _copies(client, token, fg)
    assert (copy["name"], copy["databases"], copy["library"]) == ("steel production", [background], False)

    r = client.post("/api/v1/bundle/export", json={"database": fg}, headers=token)
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(r.json()["base64"]))) as z:
        graph = json.loads(z.read("graph.json"))
    assert [e["amount"] for e in graph["exchanges"] if e["activity"] == code and e["input_code"] == "elec"] == [2]


def test_the_suppliers_copied_along_and_a_duplicate_are_named_too(client, token, background, fg):
    code = _localize(client, token, background, fg, depth=2)
    r = client.post("/api/v1/model/activities/duplicate", json={"database": fg, "code": code}, headers=token)
    assert r.status_code == 200, r.text
    assert [c["name"] for c in _copies(client, token, fg)] == [
        "electricity", "steel production", "steel production (copy)",
    ]


def test_the_same_name_in_another_place_is_not_a_copy(client, token, background, fg):
    own = {"database": fg, "name": "electricity", "unit": "kWh", "location": "FR"}
    assert client.post("/api/v1/model/activities", json=own, headers=token).status_code == 200
    assert _copies(client, token, fg) == []


def test_a_copy_kept_in_the_library_is_marked_as_such(client, token, background, fg, monkeypatch):
    act = {"name": "steel production", "reference product": "steel", "location": "RER"}
    monkeypatch.setattr(localized_copies.bundle, "library_closure", lambda _db: [act])
    [copy] = _copies(client, token, fg)
    assert copy["library"] is True


def test_a_background_database_is_refused(client, token, background):
    r = client.get(f"/api/v1/bundle/localized?database={background}", headers=token)
    assert r.status_code == 409
