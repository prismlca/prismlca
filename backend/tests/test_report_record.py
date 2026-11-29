"""Who wrote a chapter, how its wording was accepted, and whether anybody read it — three facts.

They used to be read off each other: the origin off "did this write name a model", the rule off "is
there a review record", the reading off the same record. These tests hold them apart: the author's
decisions about typed numbers move none of them, the stored rule is what judges the chapter later,
and a record that holds nothing but typed numbers is no reading.
"""
from __future__ import annotations

import copy

import pytest

from prism_lca.engine import (
    report_gate,
    report_pipeline,
    report_record,
    report_release,
    report_review,
)
from prism_lca.engine.report_store import ReportStore

DB = "rc"

DATA = {
    "study": {"functional_unit": "1 bottle"},
    "results": [{"method_label": "t / gwp", "unit": "kg CO2-Eq", "score": 1.234}],
    "hotspots": [
        {"name": "Cardboard box production", "code": "box", "database": "bg", "share": 0.62, "share_percent": 62.0, "share_text": "62.0 %"},
        {"name": "Lorry transport", "code": "lorry", "database": "bg", "share": 0.21, "share_percent": 21.0, "share_text": "21.0 %"},
    ],
    "contribution": {
        "unit": "kg CO2-Eq",
        "groups": [{"key": "Packaging", "label": "Packaging", "share": 0.548, "share_percent": 54.8, "share_text": "54.8 %"}],
    },
    "subjects": [],
    "parameters": [],
    "report": {"significance_percent": 5.0, "significance_text": "5 %"},
}

#: One typed number the gate matches to the packaging share.
TYPED = "Packaging carries about 55 % of the impact."
#: A word reading: the gate's own check takes "lower … below the higher" for a comparison the figures
#: contradict, a reader sees that the sentence is right. Refused by the gate, left to a reader on the contract.
COMPARED = "The lower share is {{diff(hotspots.0.share_percent, hotspots.1.share_percent)}} points below the higher one."


@pytest.fixture
def numbers(monkeypatch):
    state = {"data": copy.deepcopy(DATA)}

    def fake(database, report_id, body):  # noqa: ARG001
        return ReportStore().get(database, report_id), state["data"]

    monkeypatch.setattr(report_pipeline, "analysis_snapshot", fake)
    return state


def _chapter(client, token, kind: str = "prose") -> tuple[dict, dict, str]:
    rep = client.post(
        "/api/v1/report/create",
        json={"database": DB, "lang": "en", "methods": [["t", "gwp"]], "subjects": [{"database": DB, "code": "a"}]},
        headers=token,
    ).json()
    sec = client.post(f"/api/v1/report/one/{DB}/{rep['id']}/sections", json={"kind": kind}, headers=token).json()
    return rep, sec, f"/api/v1/report/one/{DB}/{rep['id']}"


def _stored(rep, sec) -> dict:
    return next(s for s in ReportStore().get(DB, rep["id"])["sections"] if s["id"] == sec["id"])


def _propose(client, token, url, sec, text, **extra) -> dict:
    r = client.post(
        f"{url}/sections/{sec['id']}/proposal",
        json={"text": text, "store": True, "model": "writer-x", **extra},
        headers=token,
    )
    assert r.status_code == 200, r.text
    assert r.json()["stored"] is True, r.text
    return r.json()


def _facts(rep, sec) -> dict:
    """The three facts, and what follows from the first."""
    section = _stored(rep, sec)
    return {
        "origin": report_record.origin_fields(section),
        "needs_release": report_record.needs_release(section),
        "rule": report_record.rule(section),
        "answers": report_record.accepted_by(section),
        "read": report_review.reading(section) is not None,
    }


# ---- what a write records --------------------------------------------------------------------


def test_a_written_chapter_records_origin_rule_and_maker(client, token, project, numbers):
    rep, sec, url = _chapter(client, token)
    _propose(client, token, url, sec, "The result is {{results.0.score}}.")
    section = _stored(rep, sec)
    assert (section["source"], section["model"]) == ("ai", "writer-x")
    assert section["accepted"]["rule"] == report_record.GATE and section["accepted"]["by"] is None
    assert (section["changed"]["by"], section["changed"]["name"]) == ("model", "writer-x")
    assert report_review.reading(section) is None

    _propose(client, token, url, sec, "The result stays {{results.0.score}}.", reviewed_by="reader-y", review={"rounds": 1})
    section = _stored(rep, sec)
    assert (section["accepted"]["rule"], section["accepted"]["by"]) == (report_record.CONTRACT_READ, "reader-y")
    assert report_review.reading(section)["reviewer"] == "reader-y"


def test_a_hand_edit_is_the_authors_wording_and_nobody_accepted_it(client, token, project, numbers):
    rep, sec, url = _chapter(client, token)
    _propose(client, token, url, sec, "The result is {{results.0.score}}.", reviewed_by="reader-y", review={"rounds": 1})
    r = client.post(f"{url}/sections/{sec['id']}", json={"kind": "prose", "text": "The result is {{results.0.score}} today."}, headers=token)
    assert r.status_code == 200, r.text
    section = _stored(rep, sec)
    # Still the model's chapter — an edit does not make the author its writer — but the wording is the
    # author's, and no rule accepted it: the gate judges it from here on.
    assert (section["source"], section["model"]) == ("ai", "writer-x")
    assert section["changed"]["by"] == "author"
    assert "accepted" not in section and report_record.rule(section) == report_record.GATE


def test_saving_the_same_text_makes_no_new_wording(client, token, project, numbers):
    rep, sec, url = _chapter(client, token)
    _propose(client, token, url, sec, "The result is {{results.0.score}}.")
    before = _stored(rep, sec)
    # The editor saves when it loses focus, changed or not.
    client.post(f"{url}/sections/{sec['id']}", json={"kind": "prose", "text": before["text"]}, headers=token)
    after = _stored(rep, sec)
    assert after["changed"] == before["changed"] and after["accepted"] == before["accepted"]
    assert "revisions" not in after


# ---- typed numbers: the author's decisions move none of the three ----------------------------


@pytest.mark.parametrize("read", [False, True])
def test_replacing_a_typed_number_keeps_origin_release_and_reading(client, token, project, numbers, read):
    rep, sec, url = _chapter(client, token)
    reader = {"reviewed_by": "reader-y", "review": {"rounds": 2, "issues": []}} if read else {}
    _propose(client, token, url, sec, TYPED, keep_numbers=True, **reader)
    before = _facts(rep, sec)
    assert before["needs_release"] and before["read"] is read
    assert before["rule"] == (report_record.CONTRACT_READ if read else report_record.GATE)
    generated = before["origin"]["generated_at"]

    point = _stored(rep, sec)["ai_review"]["issues"][0]
    r = client.post(
        f"{url}/sections/{sec['id']}/replace-number",
        json={"quote": point["quote"], "path": "contribution.groups.0.share_text", "offset": point["offset"]},
        headers=token,
    )
    assert r.status_code == 200 and r.json()["stored"] is True, r.text
    section = _stored(rep, sec)
    assert section["text"] == "Packaging carries about {{contribution.groups.0.share_text}} of the impact."
    after = _facts(rep, sec)
    # Who wrote it, and when: the author carried out a repair, the model wrote the chapter.
    assert after["origin"] == before["origin"] and after["origin"]["generated_at"] == generated
    assert (after["origin"]["source"], after["origin"]["model"]) == ("ai", "writer-x")
    # The release requirement: still a chapter that waits for the author's approval.
    assert after["needs_release"] is True
    assert report_release.status(section, "none")[0] == "pending"
    # The rule and the reading: a read chapter stays read, an unread one stays unread.
    assert (after["rule"], after["answers"], after["read"]) == (before["rule"], before["answers"], read)
    # The repair is the author's wording, and the log says "Repair", not "Write".
    assert section["changed"]["by"] == "author"
    log = client.get("/api/v1/model/audit", headers=token).json()
    written = [str(e) for e in log if e["action"] == "write_report_chapter"]
    assert len(written) == 2 and sum("Repair chapter" in line for line in written) == 1


@pytest.mark.parametrize("read", [False, True])
def test_keeping_a_typed_number_keeps_origin_release_and_reading(client, token, project, numbers, read):
    rep, sec, url = _chapter(client, token)
    reader = {"reviewed_by": "reader-y", "review": {"rounds": 2, "issues": []}} if read else {}
    _propose(client, token, url, sec, TYPED, keep_numbers=True, **reader)
    before, record = _facts(rep, sec), {k: _stored(rep, sec).get(k) for k in ("accepted", "changed", "text")}
    point = _stored(rep, sec)["ai_review"]["issues"][0]
    r = client.post(
        f"{url}/sections/{sec['id']}/keep-point",
        json={"quote": point["quote"], "reason": "The supplier's figure", "offset": point["offset"]},
        headers=token,
    )
    assert r.status_code == 200, r.text
    section = _stored(rep, sec)
    assert section["ai_review"]["issues"][0]["status"] == "kept"
    assert _facts(rep, sec) == before
    assert {k: section.get(k) for k in ("accepted", "changed", "text")} == record
    assert report_release.status(section, "none")[0] == "pending"
    # Deciding about a number is not reading the chapter.
    assert (report_review.reading(section) is not None) is read


def test_a_record_of_typed_numbers_alone_is_no_reading(client, token, project, numbers):
    """The out-of-date check trusts a reading over its own word check while the figures stand. A chapter
    nobody read must not borrow that trust from the numbers the writer left typed out."""
    rep, sec, url = _chapter(client, token)
    _propose(client, token, url, sec, TYPED, keep_numbers=True)
    section = _stored(rep, sec)
    assert report_review.current_review(section) is not None  # the points are there
    assert report_review.reading(section) is None  # a reading is not
    assert report_record.contract_decides(section) is False


# ---- the rule decides later --------------------------------------------------------------------


def _with_rule(section: dict, rule: str, by: str | None) -> dict:
    return {**section, "accepted": report_record.accepted(rule, by, section["text"])}


def test_the_recorded_rule_judges_the_stored_text(client, token, project, numbers):
    """`gate_block` asks what the store would refuse about the chapter as it stands. For a chapter
    accepted on the contract the word readings are somebody else's — the reader's, or the client's that
    wrote it — and only the contract is asked, reader or not."""
    rep, sec, url = _chapter(client, token, "contribution")
    _propose(client, token, url, sec, COMPARED, reviewed_by="reader-y", review={"rounds": 1, "issues": []})
    report = ReportStore().get(DB, rep["id"])
    section = _stored(rep, sec)
    data = numbers["data"]

    by_gate = report_gate.gate_block(_with_rule(section, report_record.GATE, None), report, data)
    assert by_gate is not None and by_gate["kind"] == "gate"
    # Accepted on the contract without a reader: judged on the contract, not by the word lists.
    unread = _with_rule({k: v for k, v in section.items() if k != "ai_review"}, report_record.CONTRACT_UNREAD, "Some client")
    assert report_review.reading(unread) is None
    assert report_gate.gate_block(unread, report, data) is None
    # …and with a reader, as before.
    assert report_gate.gate_block(_with_rule(section, report_record.CONTRACT_READ, "reader-y"), report, data) is None
    # A contract finding is refused under every rule: no reading makes a placeholder resolve.
    broken = {**section, "text": "The share is {{hotspots.9.share_text}}."}
    for rule in report_record.RULES:
        assert report_gate.gate_block(_with_rule(broken, rule, None), report, data) is not None


def test_a_rule_describes_one_wording_only(client, token, project, numbers):
    rep, sec, url = _chapter(client, token, "contribution")
    _propose(client, token, url, sec, "The result is {{results.0.score}}.")
    section = _with_rule(_stored(rep, sec), report_record.CONTRACT_UNREAD, "Some client")
    assert report_record.rule(section) == report_record.CONTRACT_UNREAD
    assert report_record.rule({**section, "text": section["text"] + " More."}) == report_record.GATE


def test_a_repair_of_an_unread_contract_chapter_stays_on_the_contract(client, token, project, numbers):
    """What an external client's chapter needs from "Replace": judged on the contract it was accepted
    on, and afterwards still that client's unread text."""
    rep, sec, url = _chapter(client, token)
    _propose(client, token, url, sec, TYPED, keep_numbers=True)
    store = ReportStore()
    section = _stored(rep, sec)
    store.update_section(
        DB,
        rep["id"],
        sec["id"],
        {"client": "Some client", "accepted": report_record.accepted(report_record.CONTRACT_UNREAD, "Some client", section["text"])},
    )
    point = section["ai_review"]["issues"][0]
    r = client.post(
        f"{url}/sections/{sec['id']}/replace-number",
        json={"quote": point["quote"], "path": "contribution.groups.0.share_text", "offset": point["offset"]},
        headers=token,
    )
    assert r.status_code == 200 and r.json()["stored"] is True, r.text
    after = _stored(rep, sec)
    assert (after["accepted"]["rule"], after["accepted"]["by"]) == (report_record.CONTRACT_UNREAD, "Some client")
    assert after["client"] == "Some client" and report_record.needs_release(after)
    assert report_review.reading(after) is None


def test_a_chapter_a_client_wrote_waits_for_release():
    assert report_record.needs_release({"client": "Some client", "text": "x"})
    assert report_release.status({"client": "Some client", "text": "x"}, "none")[0] == "pending"
    assert not report_record.needs_release({"source": "user", "text": "x"})


def test_a_text_written_against_an_older_wording_is_refused_before_it_is_judged(client, token, project, numbers):
    """A held draft carries the wording it was written against. Stored over a newer one, it would
    overwrite what came after it — and told only after the gate had passed, its author would first be
    sent round findings of a text that cannot be stored at all."""
    from prism_lca.engine.report_store import text_version

    rep, sec, url = _chapter(client, token)
    _propose(client, token, url, sec, "The result is {{results.0.score}}.")
    made_against = text_version("The result is {{results.0.score}}.")
    client.post(f"{url}/sections/{sec['id']}", json={"kind": "prose", "text": "A newer wording."}, headers=token)
    # A text the gate would refuse on its own (a typed number) — the answer is still "the chapter moved".
    r = client.post(
        f"{url}/sections/{sec['id']}/proposal",
        json={"text": TYPED, "store": True, "model": "writer-x", "expected_text_version": made_against},
        headers=token,
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "report_text_moved", r.text
    assert "Nothing was overwritten" in r.json()["error"]["message"]
    assert _stored(rep, sec)["text"] == "A newer wording."
    # A check without storing is still a check: the writer's own revision loop asks that way.
    r = client.post(
        f"{url}/sections/{sec['id']}/proposal",
        json={"text": TYPED, "store": False, "model": "writer-x", "expected_text_version": made_against},
        headers=token,
    )
    assert r.status_code == 200 and r.json()["stored"] is False
