"""What the app does later with a chapter an agent wrote or changed from outside.

The chapter is the client's, and every step the app takes on it afterwards treats it as somebody
else's text that nobody of ours has read: the staleness check compares it against the numbers it was
written on, the author decides a number left typed, "Update report" hands it to the writer with the
client's wording kept, and a bundle carries its record along. One test per step; the release itself is
in `test_report_external`.
"""
from __future__ import annotations

import pytest
from report_study import CLIENT, DB, edit, stored

from prism_lca.engine import report_pipeline, report_record, report_snapshot, report_wait
from prism_lca.engine.report_store import ReportStore

BOX = {"name": "Box", "database": DB, "code": "box", "share_percent": 40.0, "share_text": "40.0 %"}
LORRY = {"name": "Lorry", "database": DB, "code": "lorry", "share_percent": 20.0, "share_text": "20.0 %"}
THEN = {
    "study": {"functional_unit": "1 kg"},
    "results": [{"method_label": "t / gwp", "score": 1.5, "unit": "kg CO2-Eq"}],
    "hotspots": [BOX, LORRY],
}
FLIPPED = {
    **THEN,
    "hotspots": [{**LORRY, "share_percent": 55.0, "share_text": "55.0 %"}, {**BOX, "share_percent": 30.0, "share_text": "30.0 %"}],
}
TEXT = "{{hotspots.0.name}} carries {{hotspots.0.share_text}} of the result."


@pytest.fixture(autouse=True)
def _clean():
    report_snapshot.invalidate()
    report_wait.forget()
    yield
    report_snapshot.invalidate()
    report_wait.forget()


@pytest.fixture
def faked(monkeypatch):
    """The numbers under the report, replaceable mid-test; no study is computed and nothing typeset."""
    from prism_lca.api.v1 import report_reading as reading_routes

    state = {"data": THEN}
    monkeypatch.setattr(
        report_pipeline, "analysis_snapshot", lambda database, rid, body: (ReportStore().get(database, rid), state["data"])
    )
    monkeypatch.setattr(report_wait, "ready_within", lambda database, rid, wait_s=0: None)
    monkeypatch.setattr(report_wait, "warm", lambda key: True)
    monkeypatch.setattr(reading_routes, "_printed_blocks", lambda database, rid, report, data: [])
    return state


def _written(client, token, text: str = TEXT, **extra) -> tuple[dict, dict, str]:
    """A report whose contribution chapter the client wrote from empty."""
    rep = client.post(
        "/api/v1/report/create",
        json={"database": DB, "lang": "en", "subjects": [{"database": DB, "code": "a"}]},
        headers=token,
    ).json()
    sec = next(s for s in rep["sections"] if s["kind"] == "contribution")
    assert edit(client, token, rep, sec, text=text, **extra)["stored"] is True
    return rep, sec, f"/api/v1/report/one/{DB}/{rep['id']}"


def _row(client, token, url: str, sec: dict) -> dict:
    out = client.post(f"{url}/staleness", json={}, headers=token).json()
    return next(c for c in out["chapters"] if c["section_id"] == sec["id"])


def test_the_staleness_check_holds_a_clients_chapter_to_the_numbers_it_was_written_on(client, token, project, faked):
    rep, sec, url = _written(client, token)
    row = _row(client, token, url, sec)
    assert (row["remedy"], row["review"]) == ("none", "pending")
    # The ranking flips under it: the sentence keeps its member, and the check asks for a reading.
    faked["data"] = FLIPPED
    row = _row(client, token, url, sec)
    assert row["remedy"] == "review"
    assert stored(rep, sec)["bindings"]["hotspots.0"]["code"] == "box"


def test_the_author_decides_a_number_a_client_left_typed(client, token, project, faked):
    text = "Box carries 40.0 % of the result. It was weighed at 42 kg."
    rep, sec, url = _written(client, token, text, unlinked_numbers=True)
    points = stored(rep, sec)["ai_review"]["issues"]
    assert [(p["number"], p["status"]) for p in points] == [("40.0", "open"), ("42", "open")]
    # While one is open the report cannot be approved.
    release = {"section_ids": [sec["id"]], "release": True}
    assert client.post(f"{url}/reviewed", json=release, headers=token).status_code == 409

    r = client.post(
        f"{url}/sections/{sec['id']}/replace-number",
        json={"quote": points[0]["quote"], "path": "hotspots.0.share_text"},
        headers=token,
    )
    assert r.status_code == 200, r.text
    r = client.post(f"{url}/sections/{sec['id']}/keep-point", json={"quote": points[1]["quote"]}, headers=token)
    assert r.status_code == 200, r.text
    after = stored(rep, sec)
    assert after["text"] == "Box carries {{hotspots.0.share_text}} of the result. It was weighed at 42 kg."
    assert [(p["number"], p["status"]) for p in after["ai_review"]["issues"]] == [("42", "kept")]
    # The repair is the author's click on the client's chapter: still the client's, still to be released,
    # and still judged by the contract alone.
    assert after["client"] == CLIENT and report_record.needs_release(after)
    assert report_record.contract_decides(after)
    assert _row(client, token, url, sec)["review"] == "pending"
    assert client.post(f"{url}/reviewed", json=release, headers=token).status_code == 200
    assert _row(client, token, url, sec)["review"] == "released"


def test_update_report_takes_a_clients_chapter_and_keeps_its_wording_in_the_list(client, token, project, faked):
    rep, sec, url = _written(client, token)
    faked["data"] = FLIPPED
    r = client.post(f"{url}/sections/{sec['id']}/update-brief", headers=token)
    assert r.status_code == 200, r.text
    update = r.json()["update"]
    # The writer gets the client's sentence in today's positions, printing what it printed.
    assert update["text"] == TEXT.replace("hotspots.0", "hotspots.1")
    assert update["printed"] == "Box carries 30.0 % of the result."
    r = client.post(
        f"{url}/sections/{sec['id']}/proposal",
        json={
            "text": update["text"] + " {{hotspots.0.name}} leads with {{hotspots.0.share_text}}.",
            "store": True, "model": "writer-x", "snapshot_id": r.json()["snapshot_id"],
        },
        headers=token,
    )
    assert r.status_code == 200 and r.json()["stored"] is True, r.text
    after = stored(rep, sec)
    # The chapter is the writer's now, and the client's wording is the first of the earlier ones.
    assert (after["model"], after["client"], after["changed"]["by"]) == ("writer-x", None, "model")
    earlier = after["revisions"][0]
    assert earlier["text"] == TEXT and (earlier["by"]["by"], earlier["by"]["name"]) == ("client", CLIENT)
    assert _row(client, token, url, sec)["remedy"] == "none"


def test_a_bundle_carries_a_clients_chapter_with_its_record(client, token, project, faked):
    from test_bundle import fill_source

    db = fill_source(client, token)
    rep = client.post(
        "/api/v1/report/create",
        json={"database": db, "lang": "en", "name": "Outside", "subjects": [{"database": db, "code": "a"}]},
        headers=token,
    ).json()
    sec = next(s for s in rep["sections"] if s["kind"] == "contribution")
    assert edit(client, token, rep, sec, text=TEXT, db=db)["stored"] is True
    before = stored(rep, sec, db=db)

    r = client.post("/api/v1/bundle/export", json={"database": db, "preset": "model"}, headers=token)
    assert r.status_code == 200, r.text
    r = client.post("/api/v1/bundle/import", json={"content": r.json()["base64"], "name": "Copy"}, headers=token)
    assert r.status_code == 200, r.text
    listed = client.get("/api/v1/report/list/Copy", headers=token).json()
    rows = listed if isinstance(listed, list) else listed.get("reports", [])
    copy = ReportStore().get("Copy", next(row["id"] for row in rows if row["name"] == "Outside"))
    back = next(s for s in copy["sections"] if s["kind"] == "contribution")
    assert back["text"] == TEXT and back["bindings"] == before["bindings"]
    assert (back["source"], back["client"], back["model"]) == ("ai", CLIENT, None)
    assert (back["changed"]["by"], back["changed"]["name"]) == ("client", CLIENT)
    # The acceptance travels with the wording it describes: nobody read it, the contract decided.
    assert report_record.rule(back) == report_record.CONTRACT_UNREAD and report_record.accepted_by(back) == CLIENT
    # And so does the duty: the copy is a draft until its author releases the chapter.
    r = client.post(f"/api/v1/report/one/Copy/{copy['id']}/staleness", json={}, headers=token)
    assert next(c for c in r.json()["chapters"] if c["section_id"] == back["id"])["review"] == "pending"
