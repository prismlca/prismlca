"""A chapter written or changed by an agent outside the app (`engine/report_external`).

The contract decides and nothing else blocks; the chapter becomes the client's and waits for the
author's release; an untouched sentence prints what it printed; no open warning disappears; and the
client's own last edit can be taken back. The first half fakes the numbers at the snapshot boundary,
as the gate tests do, to move a ranking under a stored chapter; the second half runs the real
pipeline over a small study.
"""
from __future__ import annotations

import pytest
from report_study import CLIENT, DB, build_study
from report_study import as_client as _as_client
from report_study import edit as _edit
from report_study import read as _read
from report_study import stored as _stored

from prism_lca.engine import (
    gate_journal,
    report_pipeline,
    report_record,
    report_review,
    report_snapshot,
    report_wait,
)
from prism_lca.engine.report_store import ReportStore, text_version

BOX = {"name": "Box", "database": DB, "code": "box", "share_percent": 40.0, "share_text": "40.0 %"}
LORRY = {"name": "Lorry", "database": DB, "code": "lorry", "share_percent": 20.0, "share_text": "20.0 %"}
THEN = {
    "study": {"functional_unit": "1 kg"},
    "results": [
        {"method_label": "t / gwp", "score": 1.5, "unit": "kg CO2-Eq"},
        {"method_label": "t / energy", "score": 3.25, "unit": "MJ"},
    ],
    "hotspots": [BOX, LORRY],
}
TEXT = (
    "{{hotspots.0.name}} carries {{hotspots.0.share_text}} of the result. "
    "{{hotspots.1.name}} follows with {{hotspots.1.share_text}}."
)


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


def _report(client, token, kind: str = "contribution", text: str | None = TEXT, model: str | None = "writer-x") -> tuple[dict, dict]:
    rep = client.post(
        "/api/v1/report/create",
        json={"database": DB, "lang": "en", "subjects": [{"database": DB, "code": "a"}]},
        headers=token,
    ).json()
    sec = next(s for s in rep["sections"] if s["kind"] == kind)
    if text is not None:
        r = client.post(
            f"/api/v1/report/one/{DB}/{rep['id']}/sections/{sec['id']}/proposal",
            json={"text": text, "store": True, "model": model},
            headers=token,
        )
        assert r.status_code == 200 and r.json()["stored"] is True, r.text
    return rep, sec


def _printed(client, token, rep: dict, sec: dict) -> str:
    r = client.post(f"/api/v1/report/one/{DB}/{rep['id']}/sections/{sec['id']}/resolved", json={}, headers=token)
    return "".join(part["text"] for part in r.json()["parts"])


# ---- an edit of a chapter a model wrote -----------------------------------------------------------


def test_a_replaced_sentence_is_stored_and_the_chapter_becomes_the_clients(client, token, project, faked):
    rep, sec = _report(client, token)
    out = _edit(
        client, token, rep, sec,
        replacements=[{"old": "{{hotspots.1.name}} follows with {{hotspots.1.share_text}}.",
                       "new": "The second process, {{hotspots.1.name}}, adds {{hotspots.1.share_text}}."}],
    )
    assert out["stored"] is True and out["state"] == "ready"
    assert out["printed"] == ["The second process, Lorry, adds 20.0 %."]
    assert "release" in out and "Approve report" in out["release"]
    stored = _stored(rep, sec)
    assert stored["text"].endswith("The second process, {{hotspots.1.name}}, adds {{hotspots.1.share_text}}.")
    assert out["text_version"] == text_version(stored["text"])
    # Still the model's chapter, and now also the client's: it waits for the author's release.
    assert stored["source"] == "ai" and stored["model"] == "writer-x" and stored["client"] == CLIENT
    assert stored["changed"]["by"] == "client" and stored["changed"]["name"] == CLIENT
    assert report_record.rule(stored) == report_record.CONTRACT_UNREAD
    assert report_record.accepted_by(stored) == CLIENT and report_record.needs_release(stored)
    # The wording it replaced is the first of the earlier wordings, as the model's.
    assert stored["revisions"][0]["text"] == TEXT and stored["revisions"][0]["by"]["by"] == "model"
    # And the next reader is told both: whose chapter it was, and who changed it.
    after = _read(client, token, rep, sec)
    assert (after["origin"], after["written_by"], after["edited_by"]) == ("model", "writer-x", CLIENT)


def test_an_untouched_sentence_prints_what_it_printed_after_the_ranking_moved(client, token, project, faked):
    rep, sec = _report(client, token)
    # The lorry overtakes the box between the writing and the edit.
    faked["data"] = {
        **THEN,
        "hotspots": [{**LORRY, "share_percent": 55.0, "share_text": "55.0 %"},
                     {**BOX, "share_percent": 30.0, "share_text": "30.0 %"}],
    }
    read = _read(client, token, rep, sec)
    # In today's positions the box is at index 1, and its sentence still says "Box".
    assert read["text"].startswith("{{hotspots.1.name}} carries {{hotspots.1.share_text}}")
    before = _printed(client, token, rep, sec)
    assert before == "Box carries 30.0 % of the result. Lorry follows with 55.0 %."
    out = _edit(
        client, token, rep, sec, read,
        replacements=[{"old": "follows with", "new": "comes to"}],
    )
    assert out["stored"] is True
    after = _printed(client, token, rep, sec)
    assert after == "Box carries 30.0 % of the result. Lorry comes to 55.0 %."
    # Pinned to the members the sentences were about, by today's positions.
    pins = _stored(rep, sec)["bindings"]
    assert pins["hotspots.1"]["code"] == "box" and pins["hotspots.0"]["code"] == "lorry"


def test_what_the_edit_was_made_against_has_to_be_what_is_stored(client, token, project, faked):
    rep, sec = _report(client, token)
    read = _read(client, token, rep, sec)
    change = {"replacements": [{"old": "follows with", "new": "comes to"}]}
    moved = _edit(client, token, rep, sec, {**read, "text_version": "0" * 12}, status=409, **change)
    assert moved["error"]["code"] == "report_text_moved" and "report_read" in moved["error"]["hint"]
    r = client.post(
        f"/api/v1/report/external/{DB}/edit",
        json={"report": rep["id"], "chapter": sec["id"], **change},
        headers=_as_client(token),
    )
    assert r.status_code == 409 and r.json()["error"]["code"] == "report_edit_unanchored"
    assert _stored(rep, sec)["text"] == TEXT


def test_a_replacement_has_to_stand_exactly_once(client, token, project, faked):
    rep, sec = _report(client, token)
    twice = _edit(client, token, rep, sec, status=409, replacements=[{"old": "share_text", "new": "share_percent"}])
    assert twice["error"]["code"] == "report_edit_not_found" and "stands 2 times" in twice["error"]["message"]
    absent = _edit(client, token, rep, sec, status=409, replacements=[{"old": "Box carries", "new": "x"}])
    # The printed text is not the source: the hint says where `old` comes from.
    assert "is not in the chapter's text" in absent["error"]["message"] and "not the printed text" in absent["error"]["hint"]
    nothing = _edit(client, token, rep, sec, status=409, replacements=[{"old": "follows", "new": "follows"}])
    assert nothing["error"]["code"] == "report_edit_empty"
    assert _stored(rep, sec)["text"] == TEXT


def test_a_check_stores_nothing(client, token, project, faked):
    rep, sec = _report(client, token)
    out = _edit(client, token, rep, sec, check_only=True, replacements=[{"old": "follows with", "new": "comes to"}])
    assert out["stored"] is False and out["would_store"] is True and out["printed"] == ["Lorry comes to 20.0 %."]
    assert _stored(rep, sec)["text"] == TEXT


# ---- the contract blocks, everything else is a hint -----------------------------------------------


def test_a_typed_number_is_refused_with_the_placeholder_that_prints_it(client, token, project, faked):
    rep, sec = _report(client, token)
    out = _edit(
        client, token, rep, sec,
        replacements=[{"old": "{{hotspots.1.share_text}}.", "new": "20.0 % of the total."}],
    )
    assert out["stored"] is False and "Not stored" in out["error"]
    (refused,) = out["refused"]
    assert refused["kind"] == "literal_number" and refused["names"] == ["20.0"]
    assert {"placeholder": "{{hotspots.1.share_text}}", "prints": "20.0 %", "of": "Lorry"} in refused["candidates"]
    assert _stored(rep, sec)["text"] == TEXT


@pytest.mark.parametrize(
    ("new", "kind"),
    [
        ("{{hotspots.7.share_text}}.", "unresolved_placeholder"),
        ("{{hotspots.1.share_text}}, see {{ref:t-nothing}}.", "unknown_reference"),
        ("{{hotspots.1.share_text}} %.", "duplicated_unit"),
        # Two impact categories in one figure: no such value exists, and the refusal says why.
        ("{{sum(results.0.score, results.1.score)}}.", "unresolved_placeholder"),
    ],
)
def test_what_breaks_the_link_to_the_data_is_refused_with_its_remedy(client, token, project, faked, new, kind):
    rep, sec = _report(client, token)
    out = _edit(client, token, rep, sec, replacements=[{"old": "{{hotspots.1.share_text}}.", "new": new}])
    assert out["stored"] is False
    assert kind in [f["kind"] for f in out["refused"]], out["refused"]
    # Each says what is wrong and what the agent does about it, in terms of the tools it has.
    assert all(f.get("what") and f.get("do") for f in out["refused"])
    assert _stored(rep, sec)["text"] == TEXT


def test_a_quoted_dataset_name_the_report_does_not_know_is_a_hint_too(client, token, project, faked):
    rep, sec = _report(client, token)
    out = _edit(
        client, token, rep, sec,
        replacements=[{"old": "of the result.", "new": "of the result, modelled with the “Norwegian spruce forestry” dataset."}],
    )
    # An invented name is the client's to answer for and the author's to read: said, stored, not refused.
    assert out["stored"] is True
    (hint,) = [h for h in out["hints"] if h["kind"] == "unsupported_fact"]
    assert hint["names"] == ["Norwegian spruce forestry"] and "do" not in hint
    # Said in the agent's terms: what it read in the model stands, what it wrote from memory may not exist.
    assert hint["what"].startswith("“Norwegian spruce forestry” is quoted like the name of a dataset")
    assert "handed over" not in hint["what"] and "get_process_details" in hint["what"]
    assert "unsupported_fact" in [f["kind"] for f in _stored(rep, sec)["findings"]]


def test_a_quoted_chapter_heading_of_the_report_is_no_unknown_name(client, token, project, faked):
    """"…as set out in the chapter “Goal and scope definition”" quotes the report's own heading. Both
    clients of a practice run were told that the name appears nowhere, and one cut the reference."""
    rep, sec = _report(client, token)
    out = _edit(
        client, token, rep, sec,
        replacements=[{"old": "of the result.", "new": "of the result, within the boundaries the chapter “Goal and scope definition” sets."}],
    )
    assert out["stored"] is True and not [h for h in out.get("hints") or [] if h["kind"] == "unsupported_fact"]


def test_a_refused_number_says_what_the_agent_does_with_or_without_a_candidate():
    from prism_lca.engine.report_external import _shown

    typed = {"kind": "literal_number", "names": ["9.1"], "detail": "The figure 9.1 % is what {{a.share_text}} (Glass) prints. Write that placeholder."}
    alone = _shown(typed, refusing=True)
    # No placeholder prints it: a derivation, or — only for a number that is no result — the statement.
    assert "{{sum(a, b)}}" in alone["do"] and "unlinked_numbers=true" in alone["do"] and "candidates" not in alone
    # One prints it: the check's sentence tells the app's writer to write that one, and an agent has
    # to choose by meaning all the same — a rounded figure is printed exactly by a value the sentence
    # is not about. So the sentence is neutral, and the values close to the figure stand beside it.
    glass = {"path": "a.share_text", "prints": "9.1 %", "label": "Glass"}
    one = _shown(
        {**typed, "candidates": [glass], "near": [{"path": "c.share_text", "prints": "9.3 %", "label": "Glass"}]},
        refusing=True,
        whose={"{{a.share_text}}": "gwp › Heavy pack › Glass", "{{c.share_text}}": "gwp › Glass"},
    )
    assert one["what"] == "The figure 9.1 % is typed out; one placeholder prints exactly that today."
    assert "unlinked_numbers" not in one["do"] and "close_but_not_equal" in one["do"]
    # Whose value each is, in full: two shares of "Glass" are told apart by indicator and variant.
    assert one["candidates"] == [{"placeholder": "{{a.share_text}}", "prints": "9.1 %", "of": "gwp › Heavy pack › Glass"}]
    assert one["close_but_not_equal"] == [{"placeholder": "{{c.share_text}}", "prints": "9.3 %", "of": "gwp › Glass"}]
    # Two print it.
    two = _shown(
        {**typed, "candidates": [glass, {"path": "b.share_text", "prints": "9.1 %", "label": "Power"}]},
        refusing=True,
    )
    assert "Glass" not in two["what"] and "2 placeholders print exactly that" in two["what"]
    assert [c["of"] for c in two["candidates"]] == ["Glass", "Power"] and "means what your sentence says" in two["do"]
    assert "close_but_not_equal" not in two
    # A hint carries no order: it does not block.
    assert "do" not in _shown({"kind": "contradicted_claim", "message": "claims the largest"})


def test_values_that_are_only_close_are_never_called_exact():
    """Typed "4.2 % lower" where a variant's change prints "-4.2 %": the check files the close value
    under `candidates` (the author is offered it in the editor), and its sentence warns about the sign.
    An agent told "one placeholder prints exactly that" would swap it in and reverse the claim."""
    from prism_lca.engine.report_external import _shown

    close = {
        "kind": "literal_number", "names": ["4.2"], "near_only": True,
        "detail": "The number 4.2 is written out. Reference it as a placeholder instead. Close to it in your brief: …",
        "candidates": [{"path": "subjects.1.change_text", "prints": "-4.2 %", "label": "Pouch"}],
    }
    said = _shown(close, refusing=True, whose={"{{subjects.1.change_text}}": "gwp › Pouch"})
    assert said["what"] == "The figure 4.2 is typed out; no placeholder prints exactly that today."
    assert "candidates" not in said
    assert said["close_but_not_equal"] == [{"placeholder": "{{subjects.1.change_text}}", "prints": "-4.2 %", "of": "gwp › Pouch"}]
    # The sign stays said, in the agent's terms.
    assert "with its sign" in said["do"] and "not “… lower”" in said["do"] and "exactly the figure" not in said["do"]


def test_the_threshold_keeps_the_sentence_that_says_what_to_write():
    from prism_lca.engine.report_external import _shown

    said = "5 % is this report's significance threshold. Where the sentence names it, write {{report.significance_text}}."
    out = _shown(
        {"kind": "literal_number", "names": ["5"], "detail": said,
         "candidates": [{"path": "report.significance_text", "prints": "5 %", "label": ""},
                        {"path": "subjects.1.change_text", "prints": "-4.8 %", "label": "Pouch"}]},
        refusing=True,
    )
    # Exact and near stand side by side in that list, so nothing here calls them all exact.
    assert out["what"] == said and "exactly that today" not in out["what"]
    assert "{{report.significance_text}}" in out["do"] and "not every one listed there prints the figure exactly" in out["do"]


def test_a_remark_on_causes_speaks_of_what_an_agent_can_read():
    """The check's sentence counts the lookups the app's writer opened for the chapter. An agent
    opened none of them and cannot read them: it is told where a cause can be read with its tools."""
    from prism_lca.engine.report_external import _shown

    internal = (
        "The chapter explains causes (because, weil). You opened 3 lookups for this chapter, so a cause you "
        "READ there is yours to state. One inferred from a share is not."
    )
    said = _shown({"kind": "unverifiable_claim", "detail": internal})["what"]
    assert said.startswith("The chapter explains causes (because, weil). ")
    assert "lookup" not in said and "get_process_details" in said and "inferred from a share is not" in said
    # Another remark of that kind is passed on as it is.
    other = "The sentence states a trend the results do not show."
    assert _shown({"kind": "unverifiable_claim", "detail": other})["what"] == other


def test_a_matter_of_wording_comes_back_as_a_hint_and_does_not_block(client, token, project, faked):
    rep, sec = _report(client, token)
    # Rank two called the largest: the word lists object, the contract has nothing to say.
    out = _edit(
        client, token, rep, sec,
        replacements=[{"old": "{{hotspots.1.name}} follows with", "new": "{{hotspots.1.name}} is the largest contributor at"}],
    )
    assert out["stored"] is True
    assert "contradicted_claim" in [h["kind"] for h in out["hints"]]
    stored = _stored(rep, sec)
    assert [f["kind"] for f in stored["findings"]] == [h["kind"] for h in out["hints"]]
    # …and the freshness check does not raise the same reading again over figures that have not moved.
    r = client.post(f"/api/v1/report/one/{DB}/{rep['id']}/staleness", json={}, headers=token)
    (row,) = [c for c in r.json()["chapters"] if c["section_id"] == sec["id"]]
    assert row["remedy"] == "none" and row["review"] == "pending"


def test_a_number_without_a_placeholder_becomes_a_point_for_the_author_on_request(client, token, project, faked):
    rep, sec = _report(client, token)
    change = {"replacements": [{"old": "follows with {{hotspots.1.share_text}}.", "new": "was weighed at 42 kg."}]}
    assert _edit(client, token, rep, sec, **change)["stored"] is False
    out = _edit(client, token, rep, sec, unlinked_numbers=True, **change)
    assert out["stored"] is True and out["numbers_left_for_the_author"] == 1
    (point,) = _stored(rep, sec)["ai_review"]["issues"]
    assert point["origin"] == "typed_number" and point["number"] == "42" and point["status"] == "open"
    # Nobody read the chapter: a record of typed numbers is no reading.
    assert report_record.rule(_stored(rep, sec)) == report_record.CONTRACT_UNREAD
    # A second edit elsewhere is not asked to answer for that number again.
    again = _edit(client, token, rep, sec, replacements=[{"old": "carries", "new": "accounts for"}])
    assert again["stored"] is True
    assert [p["number"] for p in _stored(rep, sec)["ai_review"]["issues"]] == ["42"]


# ---- chapters that may not be changed, and warnings that stay ------------------------------------


def test_an_open_wording_finding_stays_open_through_an_edit(client, token, project, faked):
    rep, sec = _report(client, token)
    # The ranking flips: the chapter's sentences keep their members, and the check asks for a reading.
    faked["data"] = {
        **THEN,
        "hotspots": [{**LORRY, "share_percent": 55.0, "share_text": "55.0 %"},
                     {**BOX, "share_percent": 30.0, "share_text": "30.0 %"}],
    }
    read = _read(client, token, rep, sec)
    assert read["freshness"]["remedy"] == "review" and read["may"] == "edit"
    reported = read["freshness"]["reports"]
    out = _edit(client, token, rep, sec, read, replacements=[{"old": "of the result", "new": "of the total"}])
    assert out["stored"] is True and out["warnings_still_open"]
    after = _read(client, token, rep, sec)
    assert after["freshness"]["remedy"] == "review"
    # Every warning that was open is open, said about the same member — whose path in the stored
    # text is now the position it holds today. Only "the numbers moved", which asks for nothing, is gone.
    restated = {
        message.replace("hotspots.0", "hotspots.A").replace("hotspots.1", "hotspots.0").replace("hotspots.A", "hotspots.1")
        for message in reported
        if "may no longer" in message
    }
    assert len(restated) == 3 and restated == set(after["freshness"]["reports"])


def test_a_chapter_that_needs_an_update_is_refused_for_a_replacement_and_for_a_new_text(client, token, project, faked):
    rep, sec = _report(client, token)
    faked["data"] = {**THEN, "hotspots": [BOX]}  # the lorry left the results
    read = _read(client, token, rep, sec)
    assert read["freshness"]["remedy"] == "rewrite" and read["may"] == "nothing"
    for change in ({"replacements": [{"old": "carries", "new": "has"}]}, {"text": "{{hotspots.0.name}} leads."}):
        out = _edit(client, token, rep, sec, read, status=409, **change)
        assert out["error"]["code"] == "report_edit_refused"
        assert "needs an update first" in out["error"]["message"] and "Update report" in out["error"]["message"]
    assert _stored(rep, sec)["text"] == TEXT


def test_locked_generated_and_questioned_chapters_are_refused(client, token, project, faked):
    rep, sec = _report(client, token)
    ReportStore().update_section(DB, rep["id"], sec["id"], {"locked": True})
    locked = _edit(client, token, rep, sec, status=409, replacements=[{"old": "carries", "new": "has"}])
    assert "locked by the author" in locked["error"]["message"]
    ReportStore().update_section(DB, rep["id"], sec["id"], {"locked": False})

    generated = next(s for s in rep["sections"] if s["kind"] == "limitations")
    refused = client.post(
        f"/api/v1/report/external/{DB}/edit",
        json={"report": rep["id"], "chapter": generated["id"], "text": "New.", "text_version": text_version(""), "snapshot_id": _read(client, token, rep, sec)["snapshot_id"]},
        headers=_as_client(token),
    )
    assert refused.status_code == 409 and "no text of its own" in refused.json()["error"]["message"]

    review = {"text_version": text_version(TEXT), "reviewer": "reader-y", "issues": [],
              "questions": [{"id": "q-1", "question": "Which year?"}]}
    ReportStore().update_section(DB, rep["id"], sec["id"], {"ai_review": review})
    asked = _edit(client, token, rep, sec, status=409, replacements=[{"old": "carries", "new": "has"}])
    assert "question to the author is open" in asked["error"]["message"]
    assert _stored(rep, sec)["text"] == TEXT


def test_a_request_that_names_no_client_is_not_served(client, token, project, faked):
    rep, sec = _report(client, token)
    r = client.post(f"/api/v1/report/external/{DB}/edit", json={"report": rep["id"], "chapter": sec["id"], "text": "x"}, headers=token)
    assert r.status_code == 400 and r.json()["error"]["code"] == "report_external_no_client"


# ---- a chapter without text, and one the author wrote ----------------------------------------------


@pytest.mark.parametrize("kind", ["prose", "contribution"])
def test_a_chapter_without_text_is_written_and_shown_as_the_clients(client, token, project, faked, kind):
    rep, sec = _report(client, token, kind, text=None)
    read = _read(client, token, rep, sec)
    assert read["may"] == "write" and read["text"] == ""
    # Replacements have nothing to work on; the whole text is the only form.
    wrong = _edit(client, token, rep, sec, read, status=409, replacements=[{"old": "a", "new": "b"}])
    assert wrong["error"]["code"] == "report_edit_form" and "`text`" in wrong["error"]["hint"]
    out = _edit(client, token, rep, sec, read, text=TEXT)
    assert out["stored"] is True
    stored = _stored(rep, sec)
    assert stored["text"] == TEXT and stored["source"] == "ai" and stored["client"] == CLIENT
    assert not stored.get("model") and stored["generated_at"]
    assert stored["bindings"]["hotspots.0"]["code"] == "box" and stored["bindings"]["hotspots.1"]["code"] == "lorry"
    assert report_record.needs_release(stored) and report_record.rule(stored) == report_record.CONTRACT_UNREAD
    assert stored["written_sha"]
    r = client.post(f"/api/v1/report/one/{DB}/{rep['id']}/staleness", json={}, headers=token)
    (row,) = [c for c in r.json()["chapters"] if c["section_id"] == sec["id"]]
    assert row["remedy"] == "none" and row["review"] == "pending" and row["review_reason"] == "never"
    after = _read(client, token, rep, sec)
    assert (after["origin"], after["written_by"]) == ("client", CLIENT) and "edited_by" not in after


def test_a_hand_written_chapter_edited_from_outside_needs_release_and_keeps_the_authors_wording(client, token, project, faked):
    rep, sec = _report(client, token, text=None)
    hand = "Written by hand: {{hotspots.0.name}} leads."
    r = client.post(f"/api/v1/report/one/{DB}/{rep['id']}/sections/{sec['id']}", json={"text": hand}, headers=token)
    assert r.status_code == 200, r.text
    before = _stored(rep, sec)
    assert before.get("source") != "ai" and not report_record.needs_release(before)
    out = _edit(client, token, rep, sec, replacements=[{"old": "Written by hand: ", "new": ""}])
    assert out["stored"] is True
    after = _stored(rep, sec)
    assert report_record.needs_release(after) and after["client"] == CLIENT
    # A reader is told who changed it, and nothing about a model that never wrote it.
    seen = _read(client, token, rep, sec)
    assert seen["edited_by"] == CLIENT and "written_by" not in seen and seen.get("origin") != "model"
    # The author's wording is the first earlier one, as the author's, and can be put back as theirs.
    earlier = after["revisions"][0]
    assert earlier["text"] == hand and earlier["by"]["by"] == "author"
    r = client.post(f"/api/v1/report/one/{DB}/{rep['id']}/sections/{sec['id']}", json={"text": hand}, headers=token)
    assert r.status_code == 200, r.text
    back = _stored(rep, sec)
    assert back["text"] == hand and not report_record.needs_release(back)


def test_summary_is_refused_until_a_chapter_it_sums_up_has_text(client, token, project, faked):
    rep, summary = _report(client, token, "summary", text=None)
    read = _read(client, token, rep, summary)
    assert read["may"] == "nothing"
    out = _edit(client, token, rep, summary, read, status=409, text="The study found {{results.0.score}} kg CO2-Eq.")
    assert "none of the chapters it reads has text" in out["error"]["message"]
    results = next(s for s in rep["sections"] if s["kind"] == "lcia")
    _edit(client, token, rep, results, text="The result is {{results.0.score}} kg CO2-Eq, see {{ref:t-lcia}}.")
    read = _read(client, token, rep, summary)
    assert read["may"] == "write" and read["brief"]["sums_up"]
    out = _edit(client, token, rep, summary, read, text="The study found {{results.0.score}} kg CO2-Eq.")
    assert out["stored"] is True
    # It records the wording it was written against: a later change of claim in that chapter asks it to read again.
    assert (_stored(rep, summary)["based_on"]["sources"].get("siblings") or {}).get(results["id"])


def test_only_a_change_of_claim_asks_the_summarising_chapters_to_read_again(client, token, project, faked):
    rep, sec = _report(client, token)
    sha = _stored(rep, sec)["written_sha"]
    _edit(client, token, rep, sec, replacements=[{"old": "of the result", "new": "of the total"}])
    assert _stored(rep, sec)["written_sha"] == sha
    _edit(client, token, rep, sec, changes_claims=True, replacements=[{"old": "of the total", "new": "of the climate result"}])
    assert _stored(rep, sec)["written_sha"] != sha


# ---- taking an edit back ---------------------------------------------------------------------------


def _revert(client, token, rep: dict, sec: dict, who: str = CLIENT, status: int = 200) -> dict:
    r = client.post(
        f"/api/v1/report/external/{DB}/revert", json={"report": rep["id"], "chapter": sec["id"]}, headers=_as_client(token, who)
    )
    assert r.status_code == status, r.text
    return r.json()


def test_revert_puts_the_wording_its_pins_and_its_record_back(client, token, project, faked):
    rep, sec = _report(client, token)
    before = _stored(rep, sec)
    _edit(client, token, rep, sec, replacements=[{"old": "follows with", "new": "comes to"}])
    out = _revert(client, token, rep, sec)
    assert out["reverted"] is True and out["text_version"] == text_version(TEXT)
    after = _stored(rep, sec)
    assert after["text"] == TEXT and after["bindings"] == before["bindings"]
    # The model's chapter again, accepted as it was, and not the client's wording any more.
    assert after["model"] == "writer-x" and not after.get("client")
    assert after["changed"]["by"] == "model" and report_record.rule(after) == report_record.rule(before)
    # The client's wording is kept among the earlier ones, so nothing is lost either way.
    assert "comes to" in after["revisions"][0]["text"]
    # Nothing of the client's is left to take back.
    assert _revert(client, token, rep, sec, status=409)["error"]["code"] == "report_revert_not_yours"


def test_revert_refuses_once_the_author_or_another_client_changed_the_chapter(client, token, project, faked):
    rep, sec = _report(client, token)
    _edit(client, token, rep, sec, replacements=[{"old": "follows with", "new": "comes to"}])
    other = _revert(client, token, rep, sec, who="Claude Code 2.1", status=409)
    assert other["error"]["code"] == "report_revert_not_yours"
    mine = _stored(rep, sec)["text"]
    r = client.post(
        f"/api/v1/report/one/{DB}/{rep['id']}/sections/{sec['id']}", json={"text": mine + " The author added this."}, headers=token
    )
    assert r.status_code == 200, r.text
    refused = _revert(client, token, rep, sec, status=409)
    assert "made by the author" in refused["error"]["message"]
    assert _stored(rep, sec)["text"].endswith("The author added this.")


def test_revert_of_a_chapter_written_from_empty_leaves_it_empty_and_nobodys(client, token, project, faked):
    rep, sec = _report(client, token, "prose", text=None)
    _edit(client, token, rep, sec, text=TEXT)
    out = _revert(client, token, rep, sec)
    assert out["state"] == "empty"
    after = _stored(rep, sec)
    assert after["text"] == "" and not after.get("client") and not report_record.needs_release(after)
    assert after["revisions"][0]["text"] == TEXT


def test_revert_puts_back_what_the_edit_replaced_and_never_an_older_wording(client, token, project, faked):
    # The author wrote the chapter by hand and emptied it again; its wording is still in the list.
    rep, sec = _report(client, token, "prose", text=None)
    url = f"/api/v1/report/one/{DB}/{rep['id']}/sections/{sec['id']}"
    hand = "{{hotspots.0.name}} leads, written by hand."
    assert client.post(url, json={"text": hand}, headers=token).status_code == 200
    assert client.post(url, json={"text": ""}, headers=token).status_code == 200
    assert _stored(rep, sec)["revisions"][0]["text"] == hand
    # The client writes into the empty chapter and takes that back: empty again, not the author's old text.
    _edit(client, token, rep, sec, text=TEXT)
    assert _stored(rep, sec)["changed"]["replaced"] == ""
    assert _revert(client, token, rep, sec)["state"] == "empty"
    assert _stored(rep, sec)["text"] == ""
    # An edit records the wording it replaced, and that wording alone comes back.
    _edit(client, token, rep, sec, text=TEXT)
    _edit(client, token, rep, sec, replacements=[{"old": "carries", "new": "accounts for"}])
    assert _stored(rep, sec)["changed"]["replaced"] == text_version(TEXT)
    assert _revert(client, token, rep, sec)["state"] == "written" and _stored(rep, sec)["text"] == TEXT


# ---- what is recorded -------------------------------------------------------------------------------


def test_the_gate_journal_marks_a_clients_judgement_and_the_audit_log_names_the_client(client, token, project, faked, monkeypatch, tmp_path):
    import json

    path = tmp_path / "journal.jsonl"
    monkeypatch.setattr(gate_journal, "_path", lambda: path)
    rep, sec = _report(client, token)
    _edit(client, token, rep, sec, replacements=[{"old": "{{hotspots.1.share_text}}.", "new": "20.0 % of it."}])
    _edit(client, token, rep, sec, replacements=[{"old": "follows with", "new": "comes to"}])
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    external = [r for r in rows if r.get("client")]
    assert [r["ok"] for r in external] == [False, True] and all(r["client"] == CLIENT for r in external)
    # No tally: nobody of ours read the hints.
    assert all("hints" not in r and "reviewer" not in r for r in external)
    entries = client.get("/api/v1/model/audit", headers=token).json()
    line = next(e for e in entries if e.get("action") == "edit_report_chapter_external")
    assert CLIENT in line["summary"] and "comes to" not in line["summary"]


# ---- the real pipeline -------------------------------------------------------------------------------


@pytest.fixture
def study(client, token, project) -> dict:
    return build_study(client, token)


def test_a_client_writes_and_edits_a_chapter_of_a_real_study_and_the_export_is_a_draft_until_released(client, token, study):
    sec = next(s for s in study["sections"] if s["kind"] == "contribution")
    read = _read(client, token, study, sec)
    written = (
        "{{rank:contribution.groups.0}} carries {{contribution.groups.0.share_text}} of the result, see "
        "{{ref:t-contribution}}."
    )
    assert _edit(client, token, study, sec, read, text=written)["stored"] is True
    out = _edit(client, token, study, sec, replacements=[{"old": "of the result", "new": "of the climate result"}])
    assert out["stored"] is True and out["printed"] == ["DE carries 90.9 % of the climate result, see the table “Contribution analysis”."]
    # The export refuses a clean copy while the chapter waits for its release, and stamps the draft.
    r = client.post(f"/api/v1/report/one/{DB}/{study['id']}/bundle", json={}, headers=token)
    assert r.status_code == 409 and r.json()["error"]["code"] == "report_release_pending"
    # The author releases it: read, then approved.
    r = client.post(
        f"/api/v1/report/one/{DB}/{study['id']}/reviewed", json={"section_ids": [sec["id"]], "release": True}, headers=token
    )
    assert r.status_code == 200, r.text
    r = client.post(f"/api/v1/report/one/{DB}/{study['id']}/staleness", json={}, headers=token)
    (row,) = [c for c in r.json()["chapters"] if c["section_id"] == sec["id"]]
    assert row["review"] == "released"


# ---- no warning disappears: the comparison check, captions, and a revert ---------------------------

COMPARE = (
    "The box at {{hotspots.0.share_percent}} % is higher than the lorry at {{hotspots.1.share_percent}} %. "
    "Both are transport packaging."
)
FLIPPED = {
    **THEN,
    "hotspots": [{**LORRY, "share_percent": 55.0, "share_text": "55.0 %"}, {**BOX, "share_percent": 30.0, "share_text": "30.0 %"}],
}


def _comparisons(rep, sec, data) -> list[dict]:
    from prism_lca.engine import report_staleness

    report = ReportStore().get(DB, rep["id"])
    section = next(s for s in report["sections"] if s["id"] == sec["id"])
    return [f for f in report_staleness.verdicts(section, report, data) if f["kind"] == "comparison"]


def test_a_comparison_that_no_longer_holds_stays_reported_through_an_edit_elsewhere(client, token, project, faked):
    rep, sec = _report(client, token, text=COMPARE)
    faked["data"] = FLIPPED
    (before,) = _comparisons(rep, sec, FLIPPED)
    out = _edit(client, token, rep, sec, replacements=[{"old": "Both are transport packaging.", "new": "Both belong to the packaging."}])
    assert out["stored"] is True and before["message"] in out["warnings_still_open"]
    # The sentence still says "higher" over 30 % against 55 %: what the edit answered for is its own
    # sentence, not that one. The client's acceptance on the contract must not silence the question.
    (after,) = _comparisons(rep, sec, FLIPPED)
    # The same sentence, in the positions its members hold today.
    assert after["sentence"] == before["sentence"].replace("hotspots.0", "hotspots.A").replace(
        "hotspots.1", "hotspots.0"
    ).replace("hotspots.A", "hotspots.1")
    assert _read(client, token, rep, sec)["freshness"]["remedy"] == "review"
    # Put right by a later edit, it clears itself.
    fixed = _edit(client, token, rep, sec, replacements=[{"old": "is higher than", "new": "is lower than"}])
    assert fixed["stored"] is True and _comparisons(rep, sec, FLIPPED) == []


def _read_by_the_app(client, token, issues: list[dict]) -> tuple[dict, dict]:
    """A chapter the app's writer wrote and its second reader read, with these points left open."""
    rep, sec = _report(client, token, text=None)
    r = client.post(
        f"/api/v1/report/one/{DB}/{rep['id']}/sections/{sec['id']}/proposal",
        json={
            "text": TEXT, "store": True, "model": "writer-x", "reviewed_by": "reader-y",
            "review": {"rounds": 1, "issues": [{**i, "status": "open"} for i in issues]},
        },
        headers=token,
    )
    assert r.status_code == 200 and r.json()["stored"] is True, r.text
    return rep, sec


FIRST = {"quote": "carries", "problem": "doubt about the first sentence"}
SECOND = {"quote": "follows with", "problem": "doubt about the second sentence"}


def test_a_readers_point_on_a_sentence_the_edit_leaves_alone_stays_with_the_chapter(client, token, project, faked):
    """An agent corrects one sentence; the author's open decision about another sentence used to
    vanish from the page with it. The doubt was never about the wording that changed."""
    rep, sec = _read_by_the_app(client, token, [FIRST])
    out = _edit(client, token, rep, sec, replacements=[{"old": "follows with", "new": "adds"}])
    assert out["stored"] is True and "reader_points_lapsed" not in out
    assert _read(client, token, rep, sec)["open_points"] == [FIRST]
    # The point stands; a reading of the present wording it is not. Nobody of the app's has read what
    # the chapter says now, and the record says so: no reader, the client's acceptance, release pending.
    stored = _stored(rep, sec)
    assert stored["ai_review"]["reviewer"] is None and stored["ai_review"]["verdict"] == "open_points"
    assert report_review.reading(stored) is None
    assert report_record.rule(stored) == report_record.CONTRACT_UNREAD and report_record.needs_release(stored)
    # The author decides it as before: kept as written, with no model called.
    r = client.post(
        f"/api/v1/report/one/{DB}/{rep['id']}/sections/{sec['id']}/keep-point", json={"quote": "carries"}, headers=token
    )
    assert r.status_code == 200 and r.json()["ai_review"]["verdict"] == "accepted", r.text
    assert "open_points" not in _read(client, token, rep, sec)


def test_a_readers_point_on_the_sentence_the_edit_changes_leaves_with_it_and_the_agent_is_told(
    client, token, project, faked
):
    rep, sec = _read_by_the_app(client, token, [FIRST, SECOND])
    out = _edit(client, token, rep, sec, replacements=[{"old": "follows with", "new": "adds"}])
    # The doubt about the second sentence described a wording that is gone — as under an edit by hand.
    # Nobody may miss that it went; the doubt about the first sentence is still on the page.
    assert out["stored"] is True and out["reader_points_lapsed"].startswith("1 open point of the app's second reader")
    assert "the earlier wording keeps it" in out["reader_points_lapsed"]
    assert _read(client, token, rep, sec)["open_points"] == [FIRST]
    # Both are kept with the wording they were about, and come back with it.
    assert _revert(client, token, rep, sec)["reverted"] is True
    assert _read(client, token, rep, sec)["open_points"] == [FIRST, SECOND]
    assert report_review.reading(_stored(rep, sec))["reviewer"] == "reader-y"


def test_a_rewrite_of_the_whole_chapter_keeps_the_point_only_where_the_sentence_is_kept(client, token, project, faked):
    rep, sec = _read_by_the_app(client, token, [FIRST, SECOND])
    first, _second = TEXT.split(". ", 1)
    out = _edit(client, token, rep, sec, text=f"{first}. The lorry comes second with {{{{hotspots.1.share_text}}}}.")
    assert out["stored"] is True and "1 open point" in out["reader_points_lapsed"]
    assert _read(client, token, rep, sec)["open_points"] == [FIRST]
    # A check that stores nothing takes no point away.
    rep, sec = _read_by_the_app(client, token, [FIRST, SECOND])
    tried = _edit(client, token, rep, sec, check_only=True, replacements=[{"old": "follows with", "new": "adds"}])
    assert tried["would_store"] is True and "reader_points_lapsed" not in tried
    assert _read(client, token, rep, sec)["open_points"] == [FIRST, SECOND]


def test_which_points_stand_is_decided_by_the_sentence_and_by_the_quote_where_no_sentence_holds_it():
    from prism_lca.engine.report_external import _standing

    before = "Glass carries 40 % of the result. The lorry follows with 20 %. Both are packaging."
    after = "Glass carries 40 % of the result. The lorry adds 20 %. Both are packaging."
    glass, lorry = {"quote": "carries 40 %"}, {"quote": "The lorry follows with 20 %."}
    assert _standing([glass, lorry], before, after) == ([glass], [lorry])
    # The quoted words survive, the sentence around them does not: the doubt was about that sentence.
    part = {"quote": "20 %"}
    assert _standing([part], before, after) == ([], [part])
    # A quote across two sentences has no sentence to stand in: it stands while it stands word for word.
    across = {"quote": "of the result. The lorry"}
    assert _standing([across], before, after) == ([across], [])
    assert _standing([across], before, "Glass carries 40 %. The lorry adds 20 %.") == ([], [across])
    # A record that cut a long quote, or a point without one, cannot be placed: it leaves.
    cut, empty = {"quote": "Glass carries 40 % of the res…"}, {"quote": ""}
    assert _standing([cut, empty], before, after) == ([], [cut, empty])


def test_revert_brings_the_open_findings_of_the_earlier_wording_back(client, token, project, faked):
    rep, sec = _report(client, token)
    faked["data"] = FLIPPED
    before = _read(client, token, rep, sec)["freshness"]
    assert before["remedy"] == "review" and before["reports"]
    _edit(client, token, rep, sec, replacements=[{"old": "of the result", "new": "of the total"}])
    _revert(client, token, rep, sec)
    stored = _stored(rep, sec)
    assert stored["text"] == TEXT and stored["bindings"]["hotspots.0"]["code"] == "box"
    # The wording is back with the record it had: what was open about it is open again, word for word.
    after = _read(client, token, rep, sec)["freshness"]
    assert after["remedy"] == "review" and after["reports"] == before["reports"]


def test_a_refusal_puts_the_reason_outside_the_quotation_and_names_the_remedy_it_is_sure_of():
    """Three refusals a client ran into while writing a report from empty chapters."""
    from prism_lca.engine.report_external import _shown

    # A derivation the check cannot work out: its reason stood inside the quotation marks of the thing
    # that "does not exist", and the remedy said to look up a path that exists.
    path = "percent(parameters.10.amount, 1) — percent takes two values from the data, not a constant."
    derived = _shown({"kind": "unresolved_placeholder", "path": path, "detail": f"“{path}” does not exist."}, refusing=True)
    assert derived["what"] == "“{{percent(parameters.10.amount, 1)}}” cannot be worked out: percent takes two values from the data, not a constant."
    assert "factor(a, 0.01)" in derived["do"] and "look it up" not in derived["do"]
    # A rank declaration built on a field: the path is real, the form is not.
    ranked = _shown({"kind": "unresolved_placeholder", "path": "rank:inventory.flows.0.flow", "detail": "…"}, refusing=True)
    assert "never one of its fields" in ranked["what"] and ranked["do"].startswith("Write {{rank:inventory.flows.0}}")
    # A path that simply is not there keeps the plain sentence and the lookup.
    gone = _shown({"kind": "unresolved_placeholder", "path": "hotspots.7.share_text", "detail": "…"}, refusing=True)
    assert gone["what"].startswith("“hotspots.7.share_text” does not exist") and "look it up" in gone["do"]
    # …and so does a declaration on a list that carries no rank.
    unranked = _shown({"kind": "unresolved_placeholder", "path": "rank:subjects.0", "detail": "…"}, refusing=True)
    assert "does not exist" in unranked["what"] and "look it up" in unranked["do"]
    # A typed figure a parameter holds: the sentence names its placeholders, the remedy must not deny them.
    held = {
        "kind": "literal_number", "names": ["250"],
        "detail": "The number 250 is the current value of parameter 'fill_volume_l'. Write it as {{parameters.15.amount}} (the unit is {{parameters.15.unit}}).",
    }
    said = _shown(held, refusing=True)
    assert "No placeholder prints this figure" not in said["do"] and "the two placeholders the sentence above names" in said["do"]


def test_a_fraction_prints_as_a_percentage_through_factor_and_percent_says_so():
    from prism_lca.engine import report_bindings as rb

    data = {"parameters": [{"name": "w_sles", "amount": 0.1, "unit": "kg/kg"}]}
    assert rb.resolve("{{factor(parameters.0.amount, 0.01)}} %", data, "en")[0] == "10.00 %"
    _text, missing = rb.resolve("{{percent(parameters.0.amount, 1)}}", data, "en")
    assert any("factor(value, 0.01)" in m for m in missing)
    # `change` compares two results: a fraction shown as a percentage is not what it was mistaken for.
    _text, missing = rb.resolve("{{change(parameters.0.amount, 1)}}", data, "en")
    assert missing and not any("factor(value, 0.01)" in m for m in missing)
