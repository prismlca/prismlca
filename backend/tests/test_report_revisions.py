"""The earlier wordings of a chapter: a list, not one step back.

Each text change keeps the wording it replaces, with its pins, who made it and the chapter's record
while it stood. "Earlier wording" lets the author pick one and put it back — a text write like any
other, recognised by its text — and the wording that makes room becomes an entry itself.
"""
from __future__ import annotations

import copy

import pytest

from prism_lca.engine import report_pipeline, report_record, report_revisions
from prism_lca.engine.report_store import ReportStore, text_version

DB = "rv"

HOTSPOTS = [
    {"name": "Cardboard box production", "code": "box", "database": "bg", "share": 0.62, "share_percent": 62.0, "share_text": "62.0 %"},
    {"name": "Lorry transport", "code": "lorry", "database": "bg", "share": 0.21, "share_percent": 21.0, "share_text": "21.0 %"},
]
DATA = {
    "study": {"functional_unit": "1 kg of product"},
    "results": [{"method_label": "t / gwp", "score": 1.0, "unit": "kg CO2-Eq"}],
    "hotspots": HOTSPOTS,
    "subjects": [],
    "parameters": [],
    "report": {"significance_percent": 5.0, "significance_text": "5 %"},
}

BOX = "Cardboard box production carries {{hotspots.0.share_text}} of the result."


@pytest.fixture
def numbers(monkeypatch):
    state = {"data": copy.deepcopy(DATA)}

    def fake(database, report_id, body):  # noqa: ARG001
        return ReportStore().get(database, report_id), state["data"]

    monkeypatch.setattr(report_pipeline, "analysis_snapshot", fake)
    return state


def _chapter(client, token, kind: str = "contribution") -> tuple[dict, dict, str]:
    rep = client.post(
        "/api/v1/report/create",
        json={"database": DB, "lang": "en", "methods": [["t", "gwp"]], "subjects": [{"database": DB, "code": "a"}]},
        headers=token,
    ).json()
    sec = client.post(f"/api/v1/report/one/{DB}/{rep['id']}/sections", json={"kind": kind}, headers=token).json()
    return rep, sec, f"/api/v1/report/one/{DB}/{rep['id']}/sections/{sec['id']}"


def _stored(rep, sec) -> dict:
    return next(s for s in ReportStore().get(DB, rep["id"])["sections"] if s["id"] == sec["id"])


def _read(client, token, rep, sec) -> dict:
    """The chapter as the Report page reads it."""
    got = client.get(f"/api/v1/report/one/{DB}/{rep['id']}", headers=token).json()
    return next(s for s in got["sections"] if s["id"] == sec["id"])


def _edit(client, token, url, text: str, kind: str = "contribution") -> None:
    r = client.post(url, json={"kind": kind, "text": text}, headers=token)
    assert r.status_code == 200, r.text


def test_three_changes_can_each_be_put_back(client, token, project, numbers):
    rep, sec, url = _chapter(client, token)
    wordings = ["First wording.", "Second wording.", "Third wording.", "Fourth wording."]
    for text in wordings:
        _edit(client, token, url, text)
    listed = _read(client, token, rep, sec)["revisions"]
    assert [r["text"] for r in listed] == ["Third wording.", "Second wording.", "First wording."]
    assert all(r["by"]["by"] == "author" and r["at"] for r in listed)

    # Each of the three, oldest first — every put-back keeps the wording it replaces.
    for back in wordings[:3]:
        was = _stored(rep, sec)["text"]
        _edit(client, token, url, back)
        now = _stored(rep, sec)
        assert now["text"] == back
        texts = [r["text"] for r in now["revisions"]]
        assert texts[0] == was and back not in texts
        assert sorted([*texts, back]) == sorted(wordings)  # nothing lost, nothing doubled


def test_a_put_back_restores_the_pins_of_that_wording(client, token, project, numbers):
    rep, sec, url = _chapter(client, token)
    r = client.post(f"{url}/proposal", json={"text": BOX, "store": True, "model": "writer-x"}, headers=token)
    assert r.json()["stored"] is True, r.text
    assert _stored(rep, sec)["bindings"]["hotspots.0"]["code"] == "box"
    # The ranking swaps, and two more wordings follow — the box wording is two steps back.
    numbers["data"]["hotspots"] = [HOTSPOTS[1], HOTSPOTS[0]]
    _edit(client, token, url, "Lorry transport carries {{hotspots.0.share_text}} of the result.")
    _edit(client, token, url, "Transport leads with {{hotspots.0.share_text}}.")
    assert _stored(rep, sec)["bindings"]["hotspots.0"]["code"] == "lorry"
    kept = report_revisions.find(_stored(rep, sec), BOX)
    assert kept["bindings"]["hotspots.0"]["code"] == "box"

    _edit(client, token, url, BOX)
    # Index 0 is the lorry today, but this wording was about the box — and prints the box's share.
    assert _stored(rep, sec)["bindings"]["hotspots.0"]["code"] == "box"
    resolved = client.post(f"{url}/resolved", json={}, headers=token).json()
    assert "62.0" in str(resolved)


def test_a_put_back_brings_the_wordings_own_record_with_it(client, token, project, numbers):
    """The author's text over a model's makes the chapter the author's again, and the other way round."""
    rep, sec, url = _chapter(client, token)
    _edit(client, token, url, "Written by hand.")
    assert not report_record.needs_release(_stored(rep, sec))
    r = client.post(
        f"{url}/proposal",
        json={"text": BOX, "store": True, "model": "writer-x", "reviewed_by": "reader-y", "review": {"rounds": 1}},
        headers=token,
    )
    assert r.json()["stored"] is True, r.text
    written = _stored(rep, sec)
    assert report_record.needs_release(written) and written["revisions"][0]["by"]["by"] == "author"

    _edit(client, token, url, "Written by hand.")
    mine = _stored(rep, sec)
    assert not report_record.needs_release(mine) and mine.get("model") is None
    assert mine["changed"]["by"] == "author" and "accepted" not in mine
    kept = mine["revisions"][0]
    assert (kept["text"], kept["origin"]["model"], kept["by"]["name"]) == (BOX, "writer-x", "writer-x")
    assert kept["accepted"]["rule"] == report_record.CONTRACT_READ

    _edit(client, token, url, BOX)
    theirs = _stored(rep, sec)
    assert (theirs["source"], theirs["model"]) == ("ai", "writer-x") and report_record.needs_release(theirs)
    assert theirs["changed"]["by"] == "model"
    # Accepted as it was: the record names this very text again.
    assert report_record.rule(theirs) == report_record.CONTRACT_READ
    assert theirs["accepted"]["text_version"] == text_version(BOX)


def test_a_writer_that_arrives_at_an_earlier_wording_wrote_it_now(client, token, project, numbers):
    """Only a write without an acceptance of its own is a put-back; the gate's is the gate's."""
    rep, sec, url = _chapter(client, token)
    client.post(f"{url}/proposal", json={"text": BOX, "store": True, "model": "writer-x"}, headers=token)
    _edit(client, token, url, "Something else.")
    r = client.post(f"{url}/proposal", json={"text": BOX, "store": True, "model": "writer-z"}, headers=token)
    assert r.json()["stored"] is True, r.text
    now = _stored(rep, sec)
    assert now["model"] == "writer-z" and now["changed"]["name"] == "writer-z"
    assert [r["text"] for r in now["revisions"]] == ["Something else."]


def test_the_list_is_bounded_and_keeps_the_newest(client, token, project, numbers):
    rep, sec, url = _chapter(client, token)
    for n in range(report_revisions.MAX + 4):
        _edit(client, token, url, f"Wording {n}.")
    texts = [r["text"] for r in _stored(rep, sec)["revisions"]]
    last = report_revisions.MAX + 3
    assert texts == [f"Wording {n}." for n in range(last - 1, last - 1 - report_revisions.MAX, -1)]


def test_a_report_from_before_the_list_opens_with_its_previous_wording(client, token, project, numbers):
    rep, sec, url = _chapter(client, token)
    _edit(client, token, url, BOX)
    store = ReportStore()

    def to_old_shape(reports: list[dict]) -> bool:
        section = next(s for r in reports for s in r["sections"] if s["id"] == sec["id"])
        section.pop("revisions", None)
        section["previous"] = {"text": "The wording before.", "at": "2026-01-02T18:04:05+00:00", "bindings": {"hotspots.0": {"code": "box"}}}
        return True

    store.edit_reports(DB, to_old_shape)
    # Read: the one kept wording is the list's first entry, and `previous` is not handed out twice.
    read = _read(client, token, rep, sec)
    assert [(r["text"], r["at"]) for r in read["revisions"]] == [("The wording before.", "2026-01-02T18:04:05+00:00")]
    assert "previous" not in read
    # The next change writes the list out, the old wording behind the one just replaced.
    _edit(client, token, url, "A newer wording.")
    now = _stored(rep, sec)
    assert [r["text"] for r in now["revisions"]] == [BOX, "The wording before."] and "previous" not in now
    # And it can be put back under the pins it was kept with.
    _edit(client, token, url, "The wording before.")
    assert _stored(rep, sec)["text"] == "The wording before."


def test_a_locked_chapter_keeps_its_wording_and_its_list(client, token, project, numbers):
    rep, sec, url = _chapter(client, token)
    _edit(client, token, url, "First wording.")
    _edit(client, token, url, "Second wording.")
    client.post(url, json={"kind": "contribution", "locked": True}, headers=token)
    r = client.post(url, json={"kind": "contribution", "text": "First wording."}, headers=token)
    assert r.status_code >= 400 and r.json()["error"]["code"] == "report_section_locked"
    assert _stored(rep, sec)["text"] == "Second wording."


TYPED = "Cardboard carries about 55 % of the result."


def test_a_wording_put_back_brings_its_undecided_numbers_with_it(client, token, project, numbers):
    """A chapter stored with typed numbers cannot be approved until each is decided. Rewritten and then
    put back, it must not return without those points — it would be the same text with the same numbers,
    approvable because nothing remembered that nobody had decided about them."""
    rep, sec, url = _chapter(client, token, "prose")
    base = url.rsplit("/sections/", 1)[0]
    r = client.post(f"{url}/proposal", json={"text": TYPED, "store": True, "model": "writer-x", "keep_numbers": True}, headers=token)
    assert r.json()["stored"] is True and r.json()["typed_numbers"] == 1, r.text
    assert client.post(f"{base}/reviewed", json={}, headers=token).status_code == 409

    # Written again without the number: the chapter's record of points is now about the new text.
    r = client.post(f"{url}/proposal", json={"text": "Cardboard carries most of the result.", "store": True, "model": "writer-x"}, headers=token)
    assert r.json()["stored"] is True, r.text
    assert _stored(rep, sec).get("ai_review") is None
    kept = _stored(rep, sec)["revisions"][0]
    assert kept["text"] == TYPED and kept["review"]["issues"][0]["status"] == "open"

    _edit(client, token, url, TYPED, kind="prose")
    back = _stored(rep, sec)
    points = [i for i in back["ai_review"]["issues"] if i["origin"] == "typed_number"]
    assert [p["status"] for p in points] == ["open"]
    r = client.post(f"{base}/reviewed", json={}, headers=token)
    assert r.status_code == 409 and r.json()["error"]["code"] == "report_typed_numbers_open", r.text
    # Decided, it can be approved — and the decision travels with the wording from then on.
    r = client.post(f"{url}/keep-point", json={"quote": points[0]["quote"], "reason": "The supplier's figure"}, headers=token)
    assert r.status_code == 200, r.text
    assert client.post(f"{base}/reviewed", json={}, headers=token).status_code == 200
    _edit(client, token, url, "Something else.", kind="prose")
    _edit(client, token, url, TYPED, kind="prose")
    assert _stored(rep, sec)["ai_review"]["issues"][0]["status"] == "kept"


def test_a_second_reading_comes_back_with_its_wording(client, token, project, numbers):
    rep, sec, url = _chapter(client, token)
    review = {"rounds": 2, "issues": [{"quote": "Cardboard box", "problem": "doubt", "status": "open"}]}
    client.post(f"{url}/proposal", json={"text": BOX, "store": True, "model": "writer-x", "reviewed_by": "reader-y", "review": review}, headers=token)
    _edit(client, token, url, "Something else.")
    assert report_record.rule(_stored(rep, sec)) == report_record.GATE
    _edit(client, token, url, BOX)
    back = _stored(rep, sec)
    assert back["ai_review"]["reviewer"] == "reader-y" and back["ai_review"]["issues"][0]["status"] == "open"
    assert report_record.rule(back) == report_record.CONTRACT_READ


def test_a_wording_kept_before_points_were_kept_leaves_the_chapters_record_alone(client, token, project, numbers):
    """One step back on an older report: the record the chapter still carries may be the one that
    describes the wording being put back, and it must not be thrown away for want of a copy."""
    rep, sec, url = _chapter(client, token, "prose")
    client.post(f"{url}/proposal", json={"text": TYPED, "store": True, "model": "writer-x", "keep_numbers": True}, headers=token)
    _edit(client, token, url, "A hand edit.", kind="prose")

    def to_old_shape(reports: list[dict]) -> bool:
        section = next(s for r in reports for s in r["sections"] if s["id"] == sec["id"])
        section["previous"] = {"text": TYPED, "at": "2026-01-02T18:04:05+00:00", "bindings": {}}
        section.pop("revisions", None)
        return True

    ReportStore().edit_reports(DB, to_old_shape)
    _edit(client, token, url, TYPED, kind="prose")
    assert [i["status"] for i in _stored(rep, sec)["ai_review"]["issues"]] == ["open"]


def test_a_bundle_carries_a_wordings_points_only_when_they_name_its_text():
    review = {"reviewer": None, "issues": [{"origin": "typed_number", "status": "open"}], "text_version": text_version("Before.")}
    (kept, other) = report_revisions.clean(
        [{"text": "Before.", "review": review}, {"text": "Earlier.", "review": {**review, "text_version": "of another text"}}]
    )
    assert kept["review"] == review
    # A record about some other text is dropped — put back, this wording has no points, not foreign ones.
    assert other["review"] is None
