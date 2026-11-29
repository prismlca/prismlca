"""A revision the author asked for: what its store keeps, and what it refuses.

"Revise…" in the chapter editor hands the writer the chapter and the author's request, and the result is
stored through the ordinary proposal with `revise`. Three things set it apart from a write: the warnings
the freshness check still holds over the chapter stay standing, a chapter that needs an update is refused,
and a revision whose writer says no statement changed leaves the summary's record of the chapter alone.

The numbers are faked at the snapshot boundary, as in the other gate tests.
"""
from __future__ import annotations

import pytest

from prism_lca.engine import report_pipeline, report_staleness
from prism_lca.engine.report_store import ReportStore

DB = "pr"

DATA = {
    "study": {"functional_unit": "1 kg of product"},
    "results": [{"method_label": "t / gwp", "score": 1.0, "unit": "kg CO2-Eq"}],
    "hotspots": [
        {"name": "cardboard box production", "database": DB, "code": "box", "share_percent": 40.0,
         "share_text": "40.0 %"},
        {"name": "transport, lorry", "database": DB, "code": "lorry", "share_percent": 20.0,
         "share_text": "20.0 %"},
    ],
}
#: The box second, the lorry first: a rank moved under a chapter about the box.
SWAPPED = {**DATA, "hotspots": [DATA["hotspots"][1], DATA["hotspots"][0]]}
#: The box gone from the results: the chapter needs an update.
GONE = {**DATA, "hotspots": [DATA["hotspots"][1]]}

PLAIN = "Cardboard box production carries {{hotspots.0.share_text}} of the result."


@pytest.fixture
def moving(monkeypatch):
    state = {"data": DATA}

    def fake(database, report_id, body):  # noqa: ARG001
        return ReportStore().get(database, report_id), state["data"]

    monkeypatch.setattr(report_pipeline, "analysis_snapshot", fake)
    monkeypatch.setattr(report_staleness, "_dataset_fingerprint", lambda database, code: f"sha-{code}")
    return state


def _chapter(client, token) -> str:
    rep = client.post(
        "/api/v1/report/create",
        json={"database": DB, "lang": "en", "subjects": [{"database": DB, "code": "a"}]},
        headers=token,
    ).json()
    sec = client.post(
        f"/api/v1/report/one/{DB}/{rep['id']}/sections", json={"kind": "contribution"}, headers=token
    ).json()
    return f"/api/v1/report/one/{DB}/{rep['id']}/sections/{sec['id']}"


def _propose(client, token, url: str, text: str, **extra):
    return client.post(
        f"{url}/proposal", json={"text": text, "store": True, "model": "writer-x", **extra}, headers=token
    )


def _section(client, token, url: str) -> dict:
    report_url, _, section_id = url.rpartition("/sections/")
    report = client.get(report_url, headers=token).json()
    return next(s for s in report["sections"] if s["id"] == section_id)


def _findings(client, token, url: str) -> list[dict]:
    report_url, _, section_id = url.rpartition("/sections/")
    r = client.post(f"{report_url}/staleness", json={"section_ids": [section_id]}, headers=token)
    assert r.status_code == 200, r.text
    return next(c for c in r.json()["chapters"] if c["section_id"] == section_id)["findings"]


def _review_kinds(client, token, url: str) -> set[str]:
    return {f["kind"] for f in _findings(client, token, url) if f.get("severity") == "review"}


def test_a_revision_leaves_the_warnings_it_was_not_asked_about_standing(client, token, project, moving):
    url = _chapter(client, token)
    assert _propose(client, token, url, PLAIN).json()["stored"]
    moving["data"] = SWAPPED
    before = _review_kinds(client, token, url)
    assert before, "the swap should leave a finding for the chapter to keep"
    rebased = client.post(f"{url}/update-brief", headers=token).json()["update"]["text"]

    r = _propose(client, token, url, rebased.replace("carries", "accounts for"), revise=True)
    assert r.status_code == 200, r.text
    assert r.json()["stored"]
    assert _section(client, token, url)["text"] == rebased.replace("carries", "accounts for")
    # Still standing: the revision changed one word, not what the rank change asks of the chapter.
    assert _review_kinds(client, token, url) == before

    # The same text stored as a write is written against today's numbers, and the warning is answered.
    assert _propose(client, token, url, rebased.replace("carries", "makes up")).json()["stored"]
    assert not _review_kinds(client, token, url)


def test_a_chapter_that_needs_an_update_is_not_revised(client, token, project, moving):
    url = _chapter(client, token)
    _propose(client, token, url, PLAIN)
    assert client.post(f"{url}/update-brief", headers=token).json()["update"]["needs_update"] is False
    moving["data"] = GONE
    # Said before any model is paid to write a revision the store would refuse.
    assert client.post(f"{url}/update-brief", headers=token).json()["update"]["needs_update"] is True
    r = _propose(client, token, url, "Transport, lorry carries {{hotspots.0.share_text}}.", revise=True)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "report_needs_update", r.text
    assert _section(client, token, url)["text"] == PLAIN
    # A check is refused the same way: nothing a revision could store is worth judging.
    check = client.post(
        f"{url}/proposal", json={"text": PLAIN, "store": False, "revise": True}, headers=token
    )
    assert check.status_code == 409


def test_the_summary_keeps_its_record_when_no_statement_changed(client, token, project, moving):
    url = _chapter(client, token)
    _propose(client, token, url, PLAIN)
    written = _section(client, token, url)["written_sha"]

    _propose(client, token, url, PLAIN.replace("carries", "accounts for"), revise=True, claims_unchanged=True)
    assert _section(client, token, url)["written_sha"] == written

    # Without the writer's word, a revision is a new wording the summary has to read again.
    _propose(client, token, url, PLAIN.replace("carries", "makes up"), revise=True)
    assert _section(client, token, url)["written_sha"] != written
    # And the flag means nothing outside a revision.
    again = _section(client, token, url)["written_sha"]
    _propose(client, token, url, PLAIN, claims_unchanged=True)
    assert _section(client, token, url)["written_sha"] != again


def test_a_revision_is_its_own_line_in_the_audit_log(client, token, project, moving):
    url = _chapter(client, token)
    _propose(client, token, url, PLAIN)
    _propose(client, token, url, PLAIN.replace("carries", "accounts for"), revise=True)
    entries = client.get("/api/v1/model/audit", headers=token).json()
    revised = [e for e in entries if e["action"] == "revise_report_chapter"]
    assert len(revised) == 1
    assert "at the author's request" in revised[0]["summary"]
    assert len([e for e in entries if e["action"] == "write_report_chapter"]) == 1


def test_a_check_says_whether_the_store_would_keep_typed_numbers(client, token, project, moving):
    url = _chapter(client, token)
    typed = "Cardboard box production carries about 55 % of the result. Each box weighs 8.5 kg."
    body = {"text": typed, "store": False, "reviewed_by": "reader-y"}
    kept = client.post(f"{url}/proposal", json={**body, "keep_numbers": True}, headers=token).json()
    assert kept["ok"] is False
    assert kept["storable"] is True
    refused = client.post(f"{url}/proposal", json=body, headers=token).json()
    assert refused["storable"] is False
    # A store answers with `stored`, not with a forecast.
    assert "storable" not in _propose(client, token, url, PLAIN).json()


def test_a_changed_dataset_stays_flagged_through_a_revision(client, token, project, moving, monkeypatch):
    shas = {"box": "sha-1", "lorry": "sha-1"}
    monkeypatch.setattr(report_staleness, "_dataset_fingerprint", lambda database, code: shas[code])
    url = _chapter(client, token)
    box = {"name": "get_process_details", "args": '{"database": "pr", "code": "box"}', "result": "Corrugated board."}
    _propose(client, token, url, PLAIN, lookups=[box])
    shas["box"] = "sha-2"
    assert "sources" in _review_kinds(client, token, url)
    # The update brief leaves the outdated lookup out, so the revision comes back without it…
    brief = client.post(f"{url}/update-brief", headers=token).json()["update"]
    assert brief["lookups"] == []
    r = _propose(client, token, url, brief["text"].replace("carries", "accounts for"), lookups=[], revise=True)
    assert r.json()["stored"], r.text
    # …and the warning that the dataset changed is still there to be read.
    assert "sources" in _review_kinds(client, token, url)


def test_the_kept_record_follows_its_members_into_todays_positions():
    from prism_lca.engine import report_rebase

    pins = {"hotspots.0": {"database": DB, "code": "box"}}
    record = {
        "values": "sha",
        "ranks": {"hotspots.0": 0},
        "bands": {"hotspots.0.share_percent": {"band": "major"}, "results.0.score": {"sign": 1}},
        "leaders": {"hotspots.0.parts": "lid", "contribution.groups": "Packaging"},
    }
    moved = report_rebase.rebase_record(record, SWAPPED, pins)
    assert moved["ranks"] == {"hotspots.1": 0}
    assert moved["bands"] == {"hotspots.1.share_percent": {"band": "major"}, "results.0.score": {"sign": 1}}
    # A ranked list inside a pinned member moves with it; a top-level one stays where it is.
    assert moved["leaders"] == {"hotspots.1.parts": "lid", "contribution.groups": "Packaging"}
    # A member that left the results takes its entries with it.
    assert report_rebase.rebase_record(record, GONE, pins)["ranks"] == {}
