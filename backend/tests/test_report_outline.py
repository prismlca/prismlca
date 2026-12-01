"""A report's outline changed by an agent outside the app (`engine/report_outline`).

A chapter of a kind the report lacks, free written chapters with a title of their own, another
heading, another place; a chapter the agent added goes again while it never had text, any other removal is
the deletion the app asks the author about; and the abbreviation list explains what the document
uses and nothing else. The first half needs no numbers; the second runs the real pipeline over a
small study, because a heading, a place and an abbreviation are facts about the typeset document.
"""
from __future__ import annotations

import pytest
from report_study import CLIENT, DB, as_client, build_study, edit, read, stored

from prism_lca.engine import report_pipeline, report_snapshot, report_wait
from prism_lca.engine.report_pipeline import RenderRequest
from prism_lca.engine.report_store import ReportStore

OTHER = "Claude Code 2.1"


@pytest.fixture(autouse=True)
def _clean():
    report_snapshot.invalidate()
    report_wait.forget()
    yield
    report_snapshot.invalidate()
    report_wait.forget()


def _report(client, token) -> dict:
    return client.post(
        "/api/v1/report/create",
        json={"database": DB, "lang": "en", "name": "Outline", "subjects": [{"database": DB, "code": "a"}]},
        headers=token,
    ).json()


def _call(client, token, action: str, rep: dict, *, who: str = CLIENT, status: int = 200, **body) -> dict:
    r = client.post(
        f"/api/v1/report/outline/{DB}/{action}", json={"report": rep["id"], **body}, headers=as_client(token, who)
    )
    assert r.status_code == status, r.text
    return r.json() if status == 200 else r.json()["error"]


def _sections(rep: dict) -> list[dict]:
    return sorted(ReportStore().get(DB, rep["id"])["sections"], key=lambda s: s["order"])


def _kinds(rep: dict) -> list[str]:
    return [s["kind"] for s in _sections(rep)]


def _of(rep: dict, kind: str) -> dict:
    return next(s for s in _sections(rep) if s["kind"] == kind)


def _app(client, token, rep: dict, path: str, body: dict | None = None) -> dict:
    r = client.post(f"/api/v1/report/one/{DB}/{rep['id']}{path}", json=body or {}, headers=token)
    assert r.status_code == 200, r.text
    return r.json()


def _audit(client, token) -> list[dict]:
    """The audit log, newest line first."""
    return list(reversed(client.get("/api/v1/model/audit", headers=token).json()))


# ---- adding ---------------------------------------------------------------------------------------


def test_a_kind_the_report_lacks_is_added_at_its_place_in_the_reading_order(client, token, project):
    rep = _report(client, token)
    _app(client, token, rep, f"/sections/{_of(rep, 'methods')['id']}/delete")
    before = _kinds(rep)

    out = _call(client, token, "add", rep, kind="methods")

    assert out["added"] is True
    assert out["chapter"]["kind"] == "methods" and out["chapter"]["added_by"] == CLIENT
    kinds = _kinds(rep)
    assert kinds.index("methods") == kinds.index("inventory") + 1 and len(kinds) == len(before) + 1
    assert out["placed"] == "after “Life cycle inventory”"
    # Default settings: exactly what the app's own "Add chapter" stores, plus who added it.
    added = _of(rep, "methods")
    again = _app(client, token, rep, "/sections", {"kind": "prose", "title": "By the app"})
    assert set(added) - set(again) == {"added"}
    assert "report_edit" in out["next"]
    line = _audit(client, token)[0]
    assert line["action"] == "add_report_chapter_external" and line["client"] == CLIENT


def test_a_kind_the_report_has_is_refused_and_says_what_can_be_added(client, token, project):
    rep = _report(client, token)
    before = _kinds(rep)

    r = _call(client, token, "add", rep, kind="methods", status=409)

    assert r["code"] == "report_outline_kind_present"
    assert "one chapter of each kind" in r["message"] and "prose" in r["hint"]
    assert _kinds(rep) == before
    assert _call(client, token, "add", rep, kind="glossary", status=409)["code"] == "report_bad_kind"


def test_a_free_chapter_takes_a_title_and_the_place_after_the_chapter_named(client, token, project):
    rep = _report(client, token)

    out = _call(client, token, "add", rep, kind="prose", title="Sensitivity  of the result", after="contribution")

    assert out["chapter"]["title"] == "Sensitivity of the result" and out["placed"] == "after “Contribution analysis”"
    kinds = _kinds(rep)
    assert kinds[kinds.index("contribution") + 1] == "prose"
    # A second free chapter is fine; an untitled one would print the heading the first already has.
    assert _call(client, token, "add", rep, kind="prose", title="Outlook")["added"] is True
    r = _call(client, token, "add", rep, kind="prose", status=409)
    assert r["code"] == "report_outline_title" and "Interpretation" in r["message"]


def test_a_chapter_named_after_the_front_matter_lands_behind_all_of_it(client, token, project):
    rep = _report(client, token)

    _call(client, token, "add", rep, kind="prose", title="Preface", after="summary")

    assert _kinds(rep)[:3] == ["summary", "abbreviations", "prose"]
    # The front matter itself goes in front, wherever the caller wanted it.
    _app(client, token, rep, f"/sections/{_of(rep, 'abbreviations')['id']}/delete")
    out = _call(client, token, "add", rep, kind="abbreviations", after="conclusions")
    assert _kinds(rep)[:2] == ["summary", "abbreviations"] and "front matter" in out["note"]
    assert 'action="abbreviations"' in out["next"]


def test_what_an_added_chapter_is_for_is_said_with_it(client, token, project):
    rep = _report(client, token)
    for kind in ("references", "summary"):
        _app(client, token, rep, f"/sections/{_of(rep, kind)['id']}/delete")

    assert "generated from" in _call(client, token, "add", rep, kind="references")["next"]
    # Nothing to sum up yet: every other chapter is empty.
    assert "cannot be written yet" in _call(client, token, "add", rep, kind="summary")["next"]


# ---- renaming -------------------------------------------------------------------------------------


def test_a_rename_changes_the_heading_and_nothing_else_of_the_chapter(client, token, project):
    rep = _report(client, token)
    sec = _of(rep, "contribution")
    _app(client, token, rep, f"/sections/{sec['id']}", {"kind": "contribution", "text": "By hand."})
    _app(
        client, token, rep, f"/sections/{_of(rep, 'lcia')['id']}",
        {"kind": "lcia", "text": "The Contribution analysis chapter breaks these scores down."},
    )
    before = stored(rep, sec)

    out = _call(client, token, "rename", rep, chapter="contribution", title="Where the impact comes from")

    assert out["renamed"] is True and out["was"] == "Contribution analysis"
    after = stored(rep, sec)
    assert after["title"] == "Where the impact comes from"
    assert {k: v for k, v in after.items() if k != "title"} == {k: v for k, v in before.items() if k != "title"}
    assert [m["title"] for m in out["mentioned_by_old_name"]] == ["Life cycle impact assessment"]
    assert _audit(client, token)[0]["action"] == "rename_report_chapter_external"
    # An empty title brings the standard heading back; the same title twice is said, not stored.
    assert _call(client, token, "rename", rep, chapter=sec["id"], title="")["chapter"]["title"] == "Contribution analysis"
    assert _call(client, token, "rename", rep, chapter=sec["id"], title="", status=409)["code"] == "report_outline_unchanged"


def test_a_locked_chapter_is_not_renamed_and_a_title_is_one_line(client, token, project):
    rep = _report(client, token)
    sec = _of(rep, "methods")
    _app(client, token, rep, f"/sections/{sec['id']}", {"kind": "methods", "locked": True})

    r = _call(client, token, "rename", rep, chapter="methods", title="Method", status=409)

    assert "locked" in r["message"] and stored(rep, sec)["title"] == ""
    long = _call(client, token, "rename", rep, chapter="lcia", title="x" * 200, status=409)
    assert long["code"] == "report_outline_title"


# ---- moving ---------------------------------------------------------------------------------------


def test_a_chapter_moves_after_or_before_another_and_the_answer_carries_the_order(client, token, project):
    rep = _report(client, token)

    out = _call(client, token, "move", rep, chapter="conclusions", before="limitations")

    kinds = _kinds(rep)
    assert kinds.index("conclusions") + 1 == kinds.index("limitations")
    assert out["moved"] is True and [c["id"] for c in out["order"]] == [s["id"] for s in _sections(rep)]
    assert _call(client, token, "move", rep, chapter="conclusions", after="appendix")["placed"] == "after “Annex”"
    assert _kinds(rep).index("conclusions") == _kinds(rep).index("appendix") + 1
    assert _audit(client, token)[0]["action"] == "move_report_chapter_external"
    # Where it already stands, and a place nobody named, are answered without a store.
    assert _call(client, token, "move", rep, chapter="conclusions", after="appendix", status=409)["code"] == "report_outline_unchanged"
    assert _call(client, token, "move", rep, chapter="conclusions", status=409)["code"] == "report_outline_place"


def test_the_front_matter_stays_in_front_whatever_is_moved(client, token, project):
    rep = _report(client, token)

    for refused in (
        {"chapter": "summary", "after": "methods"},
        {"chapter": "abbreviations", "after": "methods"},
        {"chapter": "methods", "before": "summary"},
        {"chapter": "methods", "before": "abbreviations"},
    ):
        assert _call(client, token, "move", rep, status=409, **refused)["code"] == "report_outline_pinned"
    _call(client, token, "move", rep, chapter="methods", after="summary")

    assert _kinds(rep)[:3] == ["summary", "abbreviations", "methods"]


# ---- taking out -----------------------------------------------------------------------------------


def test_a_chapter_the_client_added_goes_again_while_it_is_empty(client, token, project):
    rep = _report(client, token)
    added = _call(client, token, "add", rep, kind="prose", title="Outlook")["chapter"]

    out = _call(client, token, "remove", rep, chapter=added["id"])

    assert out["removed"] is True and out["text_lost"] == "none"
    assert added["id"] not in [s["id"] for s in _sections(rep)]
    assert _audit(client, token)[0]["action"] == "remove_report_chapter_external"


def test_removing_is_only_for_the_clients_own_empty_chapter(client, token, project):
    rep = _report(client, token)
    mine = _call(client, token, "add", rep, kind="prose", title="Outlook")["chapter"]
    before = _kinds(rep)

    # The author's chapter, and another client's.
    assert _call(client, token, "remove", rep, chapter="methods", status=409)["code"] == "report_outline_not_yours"
    assert _call(client, token, "remove", rep, chapter=mine["id"], who=OTHER, status=409)["code"] == "report_outline_not_yours"
    # Its own, once it has text.
    _app(client, token, rep, f"/sections/{mine['id']}", {"kind": "prose", "text": "The author wrote here."})
    r = _call(client, token, "remove", rep, chapter=mine["id"], status=409)
    assert r["code"] == "report_outline_not_empty" and 'action="delete"' in r["hint"]

    assert _kinds(rep) == before


def test_an_emptied_chapter_that_keeps_somebody_elses_wording_is_not_removed_without_the_author(client, token, project):
    rep = _report(client, token)
    mine = _call(client, token, "add", rep, kind="prose", title="Outlook")["chapter"]
    # The author wrote into it and cleared it again: the wording is kept under "Earlier wording".
    for text in ("The author's paragraph.", ""):
        _app(client, token, rep, f"/sections/{mine['id']}", {"kind": "prose", "text": text})
    assert stored(rep, mine)["text"] == "" and stored(rep, mine)["revisions"]

    r = _call(client, token, "remove", rep, chapter=mine["id"], status=409)

    assert r["code"] == "report_outline_not_empty" and "earlier wording" in r["message"]
    asked = _call(client, token, "describe", rep, chapter=mine["id"])
    assert (asked["characters"], asked["earlier_wordings"]) == (0, 1)
    out = _call(client, token, "delete", rep, chapter=mine["id"], text_version=asked["text_version"])
    assert out["deleted"] is True and out["earlier_wordings_lost"] == 1
    assert "1 earlier wording(s)" in _audit(client, token)[0]["summary"]


def test_a_chapter_the_client_wrote_and_took_back_goes_only_with_the_author(client, token, study):
    """Revert empties a chapter written from empty; it does not unwrite it. What had text goes on a yes."""
    added = _call(client, token, "add", study, kind="prose", title="Outlook", after="contribution")["chapter"]
    text = "{{rank:contribution.groups.0}} stays the largest contribution."
    assert edit(client, token, study, added, text=text)["stored"] is True
    r = client.post(
        f"/api/v1/report/external/{DB}/revert", json={"report": study["id"], "chapter": added["id"]}, headers=as_client(token)
    )
    assert r.status_code == 200 and stored(study, added)["text"] == ""
    assert [e["text"] for e in stored(study, added)["revisions"]] == [text]

    r = _call(client, token, "remove", study, chapter=added["id"], status=409)

    assert r["code"] == "report_outline_not_empty" and 'action="delete"' in r["hint"]
    assert added["id"] in [s["id"] for s in _sections(study)]
    # The card names what goes: no text now, the client's own wording kept under "Earlier wording".
    asked = _call(client, token, "describe", study, chapter=added["id"])
    assert (asked["characters"], asked["earlier_wordings"], asked["added_by"]) == (0, 1, CLIENT)
    out = _call(client, token, "delete", study, chapter=added["id"], text_version=asked["text_version"])
    assert out["deleted"] is True and out["earlier_wordings_lost"] == 1


def test_a_deletion_takes_any_chapter_that_is_not_locked_and_says_what_went(client, token, project):
    rep = _report(client, token)
    sec = _of(rep, "contribution")
    _app(client, token, rep, f"/sections/{sec['id']}", {"kind": "contribution", "text": "Twenty characters .."})
    asked = _call(client, token, "describe", rep, chapter="contribution")
    assert asked["chapter"]["title"] == "Contribution analysis" and asked["characters"] == 20
    # The author's yes was to the text the question named: the chapter moved on, so it stays.
    moved = _call(client, token, "delete", rep, chapter="contribution", text_version="another-version", status=409)
    assert moved["code"] == "report_text_moved" and "contribution" in _kinds(rep)

    out = _call(client, token, "delete", rep, chapter="contribution", text_version=asked["text_version"])

    assert out["deleted"] is True and out["text_lost"] == "20 characters"
    assert "contribution" not in _kinds(rep)
    line = _audit(client, token)[0]
    assert line["action"] == "delete_report_chapter_external" and "20 characters" in line["summary"] and line["client"] == CLIENT
    # Locked: neither way.
    locked = _of(rep, "methods")
    _app(client, token, rep, f"/sections/{locked['id']}", {"kind": "methods", "locked": True})
    assert _call(client, token, "describe", rep, chapter="methods")["locked"] is True
    for action in ("delete", "remove"):
        assert "locked" in _call(client, token, action, rep, chapter="methods", status=409)["message"]
    assert "methods" in _kinds(rep)


def test_a_chapter_that_got_text_between_the_check_and_the_removal_stays(client, token, project, monkeypatch):
    """The conditions are judged on what is stored when the chapter goes, not on what was read before."""
    from prism_lca.engine import report_outline

    rep = _report(client, token)
    mine = _call(client, token, "add", rep, kind="prose", title="Outlook")["chapter"]
    pointing = report_outline._left_pointing

    def author_types_meanwhile(report, section, data):
        ReportStore().update_section(DB, rep["id"], mine["id"], {"text": "Typed while the agent removed."})
        return pointing(report, section, data)

    monkeypatch.setattr(report_outline, "_left_pointing", author_types_meanwhile)

    assert _call(client, token, "remove", rep, chapter=mine["id"], status=409)["code"] == "report_outline_not_empty"
    assert stored(rep, mine)["text"] == "Typed while the agent removed."


def test_a_request_that_names_no_client_is_not_served(client, token, project):
    rep = _report(client, token)

    r = client.post(f"/api/v1/report/outline/{DB}/add", json={"report": rep["id"], "kind": "prose", "title": "X"}, headers=token)

    assert r.status_code == 400 and r.json()["error"]["code"] == "report_external_no_client"


# ---- on a real study ------------------------------------------------------------------------------


@pytest.fixture
def study(client, token, project) -> dict:
    return build_study(client, token)


def _typeset(rep: dict) -> tuple[str, dict]:
    _report_def, _inputs, sources, info = report_pipeline.document(DB, rep["id"], RenderRequest())
    return str(sources["main.typ"]), info


def test_an_added_chapter_is_written_and_printed_at_the_place_named(client, token, study):
    out = _call(client, token, "add", study, kind="prose", title="What the scenarios show", after="contribution")
    sec = out["chapter"]
    assert sec["may"] == "write"

    written = "Across the scenarios {{rank:contribution.groups.0}} stays the largest contribution, see {{ref:t-contribution}}."
    assert edit(client, token, study, sec, text=written)["stored"] is True

    main, _info = _typeset(study)
    at = main.index("What the scenarios show")
    assert main.index("Contribution analysis") < at < main.index("Interpretation checks")
    assert "stays the largest contribution" in main[at:]
    assert read(client, token, study, sec)["origin"] == "client"


def test_a_rename_reaches_the_printed_heading_and_leaves_pins_and_release_alone(client, token, study):
    sec = next(s for s in study["sections"] if s["kind"] == "contribution")
    written = "{{rank:contribution.groups.0}} carries {{contribution.groups.0.share_text}} of the result."
    assert edit(client, token, study, sec, text=written)["stored"] is True
    url = f"/api/v1/report/one/{DB}/{study['id']}"
    marked = client.post(f"{url}/reviewed", json={"section_ids": [sec["id"]], "release": True}, headers=token)
    assert marked.status_code == 200, marked.text
    row = lambda: next(  # noqa: E731
        c for c in client.post(f"{url}/staleness", json={}, headers=token).json()["chapters"] if c["section_id"] == sec["id"]
    )
    before, released = stored(study, sec), row()
    assert released["review"] == "released"

    _call(client, token, "rename", study, chapter=sec["id"], title="Where the burden sits")

    after = stored(study, sec)
    assert (after["text"], after["bindings"], after["reviewed"]) == (before["text"], before["bindings"], before["reviewed"])
    # The row is the same but for the name it shows.
    assert {**row(), "title": ""} == {**released, "title": ""}
    main, _info = _typeset(study)
    assert "Where the burden sits" in main and "Contribution analysis" not in main


def test_a_deletion_names_the_chapters_left_pointing_at_what_went_with_it(client, token, study):
    lcia = next(s for s in study["sections"] if s["kind"] == "lcia")
    contribution = next(s for s in study["sections"] if s["kind"] == "contribution")
    pointing = "The totals are in {{ref:t-lcia}}; {{rank:contribution.groups.0}} leads, see {{ref:t-contribution}}."
    assert edit(client, token, study, contribution, text=pointing)["stored"] is True

    out = _call(client, token, "delete", study, chapter=lcia["id"])

    assert out["left_pointing"] == [
        {"id": contribution["id"], "title": "Contribution analysis", "references": ["t-lcia"]}
    ]
    assert "prints a gap" in out["note"]


def test_summary_and_conclusions_stand_after_an_outside_deletion_as_after_the_authors(client, token, study):
    """Two reports of one study, the same chapter deleted in each — by the author, and from outside."""
    twin = client.post(
        "/api/v1/report/create",
        json={
            "database": DB, "lang": "en", "name": "Twin", "methods": study["methods"],
            "aggregate_by": "geo", "subjects": study["subjects"],
        },
        headers=token,
    ).json()
    rows = {}
    for rep, by_author in ((study, True), (twin, False)):
        contribution = next(s for s in rep["sections"] if s["kind"] == "contribution")
        summary = next(s for s in rep["sections"] if s["kind"] == "summary")
        text = "{{rank:contribution.groups.0}} carries {{contribution.groups.0.share_text}} of the result."
        assert edit(client, token, rep, contribution, text=text)["stored"] is True
        assert edit(client, token, rep, summary, text=f"In short: {text}")["stored"] is True
        if by_author:
            _app(client, token, rep, f"/sections/{contribution['id']}/delete")
        else:
            out = _call(client, token, "delete", rep, chapter=contribution["id"])
            assert "Executive summary" in out["sums_up"]
        url = f"/api/v1/report/one/{DB}/{rep['id']}"
        chapters = client.post(f"{url}/staleness", json={}, headers=token).json()["chapters"]
        row = next(c for c in chapters if c["section_id"] == summary["id"])
        assert [f["kind"] for f in row["findings"]] == ["sources"]
        # The chapter is gone and has no name left; its id would say nothing to whoever reads this.
        said = row["findings"][0]["message"]
        assert "a chapter that has been deleted since" in said and contribution["id"] not in said
        rows[by_author] = {
            k: v for k, v in row.items() if k not in ("section_id", "generated_at", "findings", "findings_full")
        }
        assert stored(rep, summary)["text"].startswith("In short")

    assert rows[True] == rows[False]


def test_the_abbreviation_list_explains_what_the_document_uses_and_nothing_else(client, token, study):
    sec = next(s for s in study["sections"] if s["kind"] == "methods")
    text = "The indicators follow the PEF method; see {{ref:t-methods}}."
    assert edit(client, token, study, sec, text=text)["stored"] is True
    _main, info = _typeset(study)
    assert "PEF" in info["unexplained_abbreviations"]

    listed = _call(client, token, "abbreviations", study)

    assert listed["state"] == "ready" and "PEF" in listed["unexplained"]
    entry = next(a for a in listed["abbreviations"] if a["abbreviation"] == "PEF")
    assert "follow the PEF method" in entry["stands_in"] and "explained_as" not in entry

    out = _call(
        client, token, "abbreviations", study,
        expansions={"PEF": "Product Environmental Footprint", "EPD": "Environmental Product Declaration"},
    )

    assert out["stored"] is True and out["explained"] == {"PEF": "Product Environmental Footprint"}
    assert out["dropped"] == ["EPD"] and "PEF" not in out["unexplained"]
    assert ReportStore().get(DB, study["id"])["abbreviations"] == {"PEF": "Product Environmental Footprint"}
    _main, info = _typeset(study)
    assert "PEF" not in info["unexplained_abbreviations"]
    line = _audit(client, token)[0]
    assert line["action"] == "set_report_abbreviations_external" and line["client"] == CLIENT
    # A later call adds to the list and says what it replaced; what was explained stays explained.
    again = _call(client, token, "abbreviations", study, expansions={"pef": "Product Environmental Footprint (EU)"})
    assert again["replaced"] == {"PEF": "Product Environmental Footprint"}
    listed = _call(client, token, "abbreviations", study)
    assert next(a for a in listed["abbreviations"] if a["abbreviation"] == "PEF")["explained_as"].endswith("(EU)")


def test_a_list_nobody_prints_or_the_author_locked_is_not_filled(client, token, study):
    glossary = next(s for s in study["sections"] if s["kind"] == "abbreviations")
    url = f"/api/v1/report/one/{DB}/{study['id']}"
    client.post(f"{url}/sections/{glossary['id']}", json={"kind": "abbreviations", "locked": True}, headers=token)

    r = _call(client, token, "abbreviations", study, expansions={"GWP": "Global warming potential"}, status=409)
    assert "locked" in r["message"]

    client.post(f"{url}/sections/{glossary['id']}", json={"kind": "abbreviations", "locked": False}, headers=token)
    client.post(f"{url}/sections/{glossary['id']}/delete", json={}, headers=token)
    r = _call(client, token, "abbreviations", study, expansions={"GWP": "Global warming potential"}, status=409)
    assert r["code"] == "report_outline_no_glossary" and 'kind="abbreviations"' in r["hint"]
    assert "not printed" in _call(client, token, "abbreviations", study)["note"]
    assert not ReportStore().get(DB, study["id"]).get("abbreviations")
