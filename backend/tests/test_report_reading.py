"""Reports as an external agent reads them: the list, a chapter in full, and the search for a value.

The first half runs the real pipeline over a small model — three variants, two indicators, a
breakdown — because what is under test there is that the answer holds what the document prints. The
second half fakes the numbers at the snapshot boundary, as the gate tests do, to move a ranking under
a stored chapter.
"""
from __future__ import annotations

import json
import re

import pytest
from report_study import DB, build_study

from prism_lca.engine import (
    report_pipeline,
    report_portions,
    report_reading,
    report_snapshot,
    report_wait,
)
from prism_lca.engine.report_store import ReportStore


@pytest.fixture(autouse=True)
def _clean_cache():
    report_snapshot.invalidate()
    report_wait.forget()
    yield
    report_snapshot.invalidate()
    report_wait.forget()


@pytest.fixture
def study(client, token, project) -> dict:
    """A bottle drawing electricity, compared across two scenarios of one parameter, split by location."""
    return build_study(client, token)


def _section(report: dict, kind: str) -> dict:
    return next(s for s in report["sections"] if s["kind"] == kind)


def _store_text(client, token, report: dict, kind: str, text: str) -> dict:
    sec = _section(report, kind)
    r = client.post(
        f"/api/v1/report/one/{DB}/{report['id']}/sections/{sec['id']}/proposal",
        json={"text": text, "store": True, "model": "writer-x"},
        headers=token,
    )
    assert r.status_code == 200 and r.json()["stored"] is True, r.text
    return sec


def _read(client, token, **body) -> dict:
    r = client.post(f"/api/v1/report/reading/{DB}/read", json=body, headers=token)
    assert r.status_code == 200, r.text
    return r.json()


def _find(client, token, **body) -> dict:
    r = client.post(f"/api/v1/report/reading/{DB}/find", json=body, headers=token)
    assert r.status_code == 200, r.text
    return r.json()


def _app_prints(client, token, report: dict, sec: dict) -> str:
    """The chapter as the app's own "what does it say" view prints it."""
    r = client.post(
        f"/api/v1/report/one/{DB}/{report['id']}/sections/{sec['id']}/resolved", json={}, headers=token
    )
    assert r.status_code == 200, r.text
    return "".join(part["text"] for part in r.json()["parts"])


CONTRIBUTION = (
    "{{rank:contribution.groups.0}} carries {{contribution.groups.0.share_text}} of the result, see "
    "{{ref:t-contribution}}; the two groups add up to "
    "{{sum(contribution.groups.0.share_percent, contribution.groups.1.share_percent)}}."
)


# ---- the real pipeline ----------------------------------------------------------------------------


def test_the_list_names_every_chapter_with_what_may_be_done_and_the_kinds_the_report_lacks(client, token, study):
    _store_text(client, token, study, "contribution", CONTRIBUTION)
    listing = client.get(f"/api/v1/report/reading/{DB}", params={"judged": True}, headers=token).json()
    assert listing["model"] == DB and [r["name"] for r in listing["reports"]] == ["Bottle study"]
    chapters = {c["kind"]: c for c in listing["reports"][0]["chapters"]}
    assert chapters["contribution"] == {
        "id": _section(study, "contribution")["id"], "kind": "contribution", "title": "Contribution analysis",
        "state": "written", "origin": "model", "written_by": "writer-x", "may": "edit",
        "characters": len(CONTRIBUTION),
        # Storing the text computed the study, so the list can say what the staleness check finds.
        "freshness": "none",
    }
    assert chapters["introduction"]["state"] == "empty" and chapters["introduction"]["may"] == "write"
    assert chapters["limitations"]["state"] == "generated" and chapters["limitations"]["may"] == "nothing"
    # The conclusions read the chapters worth summing up, and one of them has text now; before, none had.
    assert chapters["conclusions"]["may"] == "write"
    missing = {k["kind"]: k for k in listing["reports"][0]["missing_kinds"]}
    assert set(missing) == {"datasets", "provenance"}
    assert missing["datasets"]["text"] == "generated"


def test_a_model_without_reports_answers_in_a_sentence(client, token, project):
    listing = client.get("/api/v1/report/reading/empty-model", headers=token).json()
    assert listing["reports"] == []
    assert "has no report" in listing["note"] and "Report page" in listing["note"]


def test_a_chapter_reads_with_every_placeholder_worked_out(client, token, study):
    sec = _store_text(client, token, study, "contribution", CONTRIBUTION)
    out = _read(client, token, chapters=["contribution"])
    assert out["state"] == "ready" and out["language"] == {"code": "en", "name": "English"}
    assert out["snapshot_id"]
    (chapter,) = out["chapters"]
    assert chapter["text"] == CONTRIBUTION
    # What the app prints for the same chapter, word for word.
    assert chapter["printed"] == _app_prints(client, token, study, sec)
    assert chapter["printed"].startswith("DE carries 90.9 % of the result")
    rank, share, ref, total = chapter["links"]
    assert rank == {
        "token": "{{rank:contribution.groups.0}}", "kind": "rank", "prints": "DE",
        "member": "“DE”, key=DE", "pinned": True,
    }
    assert share["prints"] == "90.9 %" and share["pinned"] is True
    assert ref["kind"] == "reference"
    assert ref["target"] == {
        "kind": "table", "shows": "each group with its impact and share for “t / gwp”",
        "chapter": "Contribution analysis",
    }
    assert total["kind"] == "derivation" and total["prints"] == "100.0 %"
    assert [(o["path"], o["prints"], o["member"]) for o in total["operands"]] == [
        ("contribution.groups.0.share_percent", "90.9", "“DE”, key=DE"),
        ("contribution.groups.1.share_percent", "9.1", "“GLO”, key=GLO"),
    ]
    assert chapter["freshness"] == {"remedy": "none", "reports": []}
    assert chapter["may"] == "edit"
    assert chapter["brief"]["comment_under_tables"] is True
    assert chapter["brief"]["assignment"].startswith("Comment on the contribution analysis")


def test_the_report_brief_is_said_once_for_all_chapters(client, token, study):
    out = _read(client, token, chapters=["introduction"])
    document = out["document"]
    assert {
        "title": "Contribution analysis", "covers": "which phases, processes and emissions carry each indicator"
    } in document["chapters"]
    assert document["settled_in"]["functional unit"] == "Goal and scope definition"
    # The chapter assignments name `told_elsewhere`, so the external brief carries it under that name.
    assert document["told_elsewhere"]["which phases, processes and emissions carry each indicator"] == (
        "Contribution analysis"
    )
    assert any("{{report.significance_text}}" in caution for caution in document["cautions"])
    assert "document_plan" not in out["chapters"][0]["brief"]


def test_tables_and_figures_come_with_label_caption_and_rows(client, token, study):
    out = _read(client, token, chapters=["lcia", "contribution"])
    lcia, contribution = out["chapters"]
    renders = {r["ref"]: r for r in lcia["renders"]}
    table = renders["{{ref:t-lcia}}"]
    assert table["kind"] == "table" and table["shows"]
    assert len(table["columns"]) == 3 and len(table["rows"]) == 3  # variant, two indicators; three variants
    figure = renders["{{ref:f-lcia-0}}"]
    assert figure["kind"] == "figure" and figure["caption"]
    assert figure["columns"] == ["variant", "score"]
    assert [row[1] for row in figure["rows"]] == ["1.1", "1.1", "1.1"]
    # A figure the report does not carry is not listed as printed.
    assert "{{ref:f-radar}}" not in renders
    grouped = {r["ref"]: r for r in contribution["renders"]}["{{ref:f-contribution}}"]
    assert grouped["columns"] == ["variant", "DE", "GLO", "total"]
    assert grouped["rows"][0] == ["Baseline", "1", "0.1", "1.1"]


def test_find_goes_from_a_printed_share_and_from_a_name_to_the_placeholder(client, token, study):
    _store_text(client, token, study, "contribution", CONTRIBUTION)
    share = _find(client, token, query="90.9 %", chapter="contribution")
    assert share["matches"][0] == {"placeholder": "{{hotspots.0.share_text}}", "prints": "90.9 %", "of": "electricity"}
    assert {"placeholder": "{{contribution.groups.0.share_text}}", "prints": "90.9 %", "of": "DE"} in share["matches"]
    assert share["in_this_chapter"] == [
        {"token": "{{contribution.groups.0.share_text}}", "prints": "90.9 %", "kind": "value", "member": "“DE”, key=DE"}
    ]
    name = _find(client, token, query="glo")
    first = name["matches"][0]
    assert first["name"] == "GLO" and first["prints_the_name"] == "{{contribution.groups.1.key}}"
    assert {"placeholder": "{{contribution.groups.1.share_text}}", "prints": "9.1 %"} in first["values"]
    assert first["as_rank_claim"] == "{{rank:contribution.groups.1}}"
    nothing = _find(client, token, query="12345")
    assert nothing["matches"] == [] and "No placeholder of this report prints that figure" in nothing["note"]
    # The sum the chapter prints is in no index — only the chapter's own derivation prints it.
    derived = _find(client, token, query="100.0 %", chapter="contribution")
    assert [o["kind"] for o in derived["in_this_chapter"]] == ["derivation"]


def test_a_found_figure_says_whose_value_it_is_down_to_indicator_and_variant(client, token, study):
    """A comparison prints one group's share once per indicator and per variant, a few tenths apart.
    The group's name alone leaves an agent to decode the path; the answer names all three."""
    listed = _find(client, token, catalogue=True, under="contributions.1.subjects.2.groups.0")
    line = next(e for e in listed["entries"] if e.startswith("{{contributions.1.subjects.2.groups.0.share_text}}"))
    figure = re.search(r"prints “([^”]+)”", line).group(1)
    found = _find(client, token, query=figure)
    everything = [*found["matches"], *found.get("close_but_not_equal", [])]
    ours = next(m for m in everything if m["placeholder"] == "{{contributions.1.subjects.2.groups.0.share_text}}")
    variant = next(m for m in _find(client, token, query="subjects.2.label")["matches"] if m["placeholder"] == "{{subjects.2.label}}")
    assert variant["prints"].startswith("S2") and ours["of"] == f"t / ap › {variant['prints']} › DE"
    # The reference variant's own value carries no variant: the indicator and the member.
    base = next(m for m in everything if m["placeholder"] == "{{contributions.1.groups.0.share_text}}")
    assert base["of"] == "t / ap › DE"


def test_the_catalogue_is_paged_and_cut_by_root(client, token, study):
    whole = _find(client, token, catalogue=True, limit=50)
    assert whole["total"] > 50 and len(whole["entries"]) == 50 and "offset=50" in whole["more"]
    assert "{{results.0.score}} prints “1.1” — t / gwp" in whole["entries"]
    # The first dimension's copy of `contributions` is one list, not two.
    assert "contributions_by_dimension" not in whole["roots"]
    results = _find(client, token, catalogue=True, under="results.1")
    assert results["total"] == whole["roots"]["results"] / 2
    assert all(entry.startswith("{{results.1.") for entry in results["entries"])
    r = client.post(f"/api/v1/report/reading/{DB}/find", json={}, headers=token)
    assert r.status_code == 422 and "catalogue=true" in r.text


def test_a_catalogue_page_ends_where_it_would_outgrow_an_answer(client, token, study, monkeypatch):
    """`limit` may ask for a thousand entries, far more than a client takes in one answer. The page
    ends at the answer budget instead, and `more` goes on from the first entry it left out."""
    whole = _find(client, token, catalogue=True, limit=1000)
    monkeypatch.setattr(report_reading, "ANSWER_CHARS", 3_000)
    first = _find(client, token, catalogue=True, limit=1000)
    count = len(first["entries"])
    assert 1 < count < len(whole["entries"])
    assert report_portions.size(first["entries"]) <= 3_000
    assert f"offset={count}" in first["more"]
    second = _find(client, token, catalogue=True, limit=1000, offset=count)
    assert second["entries"][0] == whole["entries"][count]


def test_an_empty_chapter_reads_with_its_brief_and_a_generated_one_says_where_it_comes_from(client, token, study):
    out = _read(client, token, chapters=["introduction", "limitations", "conclusions"])
    introduction, limitations, conclusions = out["chapters"]
    assert introduction["state"] == "empty" and introduction["text"] == "" and introduction["may"] == "write"
    assert "links" not in introduction and "printed" not in introduction
    assert introduction["brief"]["comment_under_tables"] is False
    assert len(introduction["brief"]["assignment"]) > 200
    assert limitations["state"] == "generated" and "text" not in limitations and "brief" not in limitations
    assert "study's own limitations" in limitations["generated_from"]
    assert "`model_info`" in limitations["generated_from"]
    assert conclusions["may"] == "nothing" and "none of the chapters it reads has text" in conclusions["why"]
    assert conclusions["brief"]["sums_up"] == []


def test_chapters_are_named_by_id_kind_or_title_and_an_unknown_one_is_refused_with_the_list(client, token, study):
    sec = _section(study, "lcia")
    for name in (sec["id"], "lcia", "Life cycle impact assessment", "life cycle impact assessment"):
        assert [c["id"] for c in _read(client, token, chapters=[name])["chapters"]] == [sec["id"]]
    r = client.post(f"/api/v1/report/reading/{DB}/read", json={"chapters": ["nonsense"]}, headers=token)
    assert r.status_code == 404 and r.json()["error"]["code"] == "report_section_not_found"
    assert f"Life cycle impact assessment ({sec['id']})" in r.json()["error"]["hint"]


def test_a_report_is_found_only_among_its_own_models_reports(client, token, study):
    # By id through another model: not found, and the answer lists that model's reports — none.
    r = client.post("/api/v1/report/reading/other/read", json={"report": study["id"]}, headers=token)
    assert r.status_code == 404 and r.json()["error"]["code"] == "report_not_found"
    # By name within its own model: found.
    assert _read(client, token, report="bottle study", chapters=["methods"])["report"]["id"] == study["id"]
    # A second report makes an unnamed call ambiguous.
    client.post(
        "/api/v1/report/create",
        json={"database": DB, "lang": "en", "name": "Second", "methods": [["t", "gwp"]],
              "subjects": [{"database": DB, "code": "bottle"}]},
        headers=token,
    )
    r = client.post(f"/api/v1/report/reading/{DB}/read", json={}, headers=token)
    assert r.status_code == 404 and r.json()["error"]["code"] == "report_not_named"
    assert "“Bottle study”" in r.json()["error"]["hint"] and "“Second”" in r.json()["error"]["hint"]


def test_a_long_answer_is_cut_at_whole_chapters(client, token, study):
    report, data = report_pipeline.analysis_snapshot(DB, study["id"], report_pipeline.RenderRequest())
    out = report_reading.read(report, data, None, budget=3000)
    assert [c["kind"] for c in out["chapters"]][0] == "summary"
    read_ids = [c["id"] for c in out["chapters"]]
    left_ids = [c["id"] for c in out["not_read"]["chapters"]]
    assert read_ids + left_ids == [s["id"] for s in sorted(report["sections"], key=lambda s: s["order"])]
    assert left_ids and "ids" in out["not_read"]["why"]
    # Through the route, the default budget: what one answer leaves out, the next call reads.
    first = _read(client, token)
    rest = _read(client, token, chapters=[c["id"] for c in first["not_read"]["chapters"]])
    assert len(json.dumps(first["chapters"], separators=(",", ":"))) < report_reading.ANSWER_CHARS + 2000
    assert [c["id"] for c in first["chapters"]] + [c["id"] for c in rest["chapters"]] == read_ids + left_ids
    assert "not_read" not in rest


def test_a_chapter_larger_than_one_answer_shows_its_tables_by_their_first_rows():
    rows = [[f"flow {i}", "1.0"] for i in range(30)]
    section = {"id": "s1", "kind": "appendix", "text": "", "order": 0}
    report = {"id": "r", "lang": "en", "sections": [section]}
    blocks = [{"type": "table", "label": "t-inventory", "key": "s1/t-inventory", "headers": ["Flow", "Amount"], "rows": rows}]
    data = {"inventory": {"flows": [{"flow": "CO2"}]}}
    roomy = report_reading.read(report, data, None, blocks=blocks)
    table = next(r for r in roomy["chapters"][0]["renders"] if r.get("ref") == "{{ref:t-inventory}}")
    assert len(table["rows"]) == 30 and "rows_total" not in table
    # Too large for one answer: the text comes first, and the tables — asked for as their own part —
    # by their first rows.
    assert "renders" in report_reading.read(report, data, None, blocks=blocks, budget=500)["chapters"][0]["left_out"]["parts"]
    tight = report_reading.read(report, data, None, blocks=blocks, budget=500, parts=["renders"])
    table = next(r for r in tight["chapters"][0]["renders"] if r.get("ref") == "{{ref:t-inventory}}")
    assert len(table["rows"]) == report_reading.TIGHT_ROWS and table["rows_total"] == 30


def test_a_cold_report_answers_computing_and_the_same_call_is_served_later(client, token, study, monkeypatch):
    import threading

    release = threading.Event()
    real = report_pipeline.analysis_snapshot

    def slow(database, report_id, body):
        release.wait(30)
        return real(database, report_id, body)

    monkeypatch.setattr(report_pipeline, "analysis_snapshot", slow)
    first = _read(client, token, chapters=["methods"], wait=0.05)
    assert first["state"] == "computing" and "same call again" in first["next"]
    assert first["progress"]["elapsed_s"] >= 0
    # Asking again while it runs starts no second build.
    assert _read(client, token, chapters=["methods"], wait=0.05)["state"] == "computing"
    assert sum(t.name.startswith("prism-report-read-") for t in threading.enumerate()) == 1
    release.set()
    assert _read(client, token, chapters=["methods"], wait=30)["state"] == "ready"


def test_a_build_that_fails_hands_its_reason_to_the_caller(client, token, study):
    bare = client.post(
        "/api/v1/report/create", json={"database": DB, "lang": "en", "name": "Bare"}, headers=token
    ).json()
    r = client.post(f"/api/v1/report/reading/{DB}/read", json={"report": bare["id"]}, headers=token)
    assert r.status_code >= 400 and r.json()["error"]["code"] == "report_incomplete"
    assert "reference process" in r.json()["error"]["message"]


# ---- a ranking that moved under a stored chapter --------------------------------------------------

BOX = {"name": "box", "database": DB, "code": "box", "share_percent": 40.0, "share_text": "40.0 %"}
LORRY = {"name": "lorry", "database": DB, "code": "lorry", "share_percent": 20.0, "share_text": "20.0 %"}
THEN = {"study": {}, "results": [{"method_label": "t / gwp", "score": 1.0, "unit": "kg CO2-Eq"}], "hotspots": [BOX, LORRY]}
MOVED = "{{hotspots.0.name}} carries {{hotspots.0.share_text}}; {{hotspots.1.name}} follows with {{hotspots.1.share_text}}."


@pytest.fixture
def faked(monkeypatch):
    """The numbers under the report, replaceable mid-test; no study is computed and no document typeset."""
    from prism_lca.api.v1 import report_reading as routes

    state = {"data": THEN}
    monkeypatch.setattr(
        report_pipeline, "analysis_snapshot", lambda database, rid, body: (ReportStore().get(database, rid), state["data"])
    )
    monkeypatch.setattr(report_wait, "ready_within", lambda database, rid, wait_s=0: None)
    monkeypatch.setattr(report_wait, "warm", lambda key: True)
    monkeypatch.setattr(report_wait, "judgeable", lambda key: True)
    monkeypatch.setattr(routes, "_printed_blocks", lambda database, rid, report, data: [])
    return state


def _written(client, token, text: str) -> tuple[dict, dict]:
    rep = client.post(
        "/api/v1/report/create",
        json={"database": DB, "lang": "en", "subjects": [{"database": DB, "code": "a"}]},
        headers=token,
    ).json()
    sec = _store_text(client, token, rep, "contribution", text)
    return rep, sec


def test_a_pinned_member_that_moved_rank_reads_in_todays_positions_and_prints_as_in_the_app(
    client, token, project, faked
):
    rep, sec = _written(client, token, MOVED)
    # The lorry overtakes the box.
    faked["data"] = {
        **THEN,
        "hotspots": [{**LORRY, "share_percent": 55.0, "share_text": "55.0 %"},
                     {**BOX, "share_percent": 30.0, "share_text": "30.0 %"}],
    }
    (chapter,) = _read(client, token, chapters=[sec["id"]])["chapters"]
    assert chapter["text"] == (
        "{{hotspots.1.name}} carries {{hotspots.1.share_text}}; {{hotspots.0.name}} follows with {{hotspots.0.share_text}}."
    )
    assert chapter["printed"] == "box carries 30.0 %; lorry follows with 55.0 %."
    assert chapter["printed"] == _app_prints(client, token, rep, sec)
    assert [(link["token"], link["prints"], link["pinned"]) for link in chapter["links"]] == [
        ("{{hotspots.1.name}}", "box", True),
        ("{{hotspots.1.share_text}}", "30.0 %", True),
        ("{{hotspots.0.name}}", "lorry", True),
        ("{{hotspots.0.share_text}}", "55.0 %", True),
    ]
    assert "name=box" in chapter["links"][0]["member"]
    # The stored chapter is untouched: reading restates, it does not rewrite.
    assert ReportStore().get(DB, rep["id"])["sections"][sec["order"]]["text"] == MOVED


def test_a_member_that_left_the_results_is_marked_gone(client, token, project, faked):
    _rep, sec = _written(client, token, MOVED)
    faked["data"] = {**THEN, "hotspots": [BOX]}
    (chapter,) = _read(client, token, chapters=[sec["id"]])["chapters"]
    assert "{{gone:hotspots.1.name}}" in chapter["text"]
    gone = chapter["links"][2]
    assert gone["gone"] is True and gone["missing"] is True and gone["pinned"] is True
    assert "name=lorry" in gone["member"]


def test_a_reference_to_nothing_says_why(client, token, project, faked):
    _rep, sec = _written(client, token, "See {{hotspots.0.name}}.")
    # Stored past the gate, as a deleted chapter leaves it behind: the reference outlives its target.
    report = ReportStore().get(DB, _rep["id"])
    ReportStore().update_section(DB, _rep["id"], sec["id"], {"text": "See {{ref:t-sensitivity}}."})
    (chapter,) = _read(client, token, chapters=[sec["id"]])["chapters"]
    (ref,) = chapter["links"]
    assert ref["missing"] is True and ref["why"]
    assert report["id"] == _rep["id"]


# ---- what may be changed --------------------------------------------------------------------------


def _chapter(**fields) -> dict:
    return {"id": "s1", "kind": "prose", "text": "Words.", **fields}


def test_what_an_agent_may_do_follows_the_chapters_own_state():
    report: dict = {"sections": []}
    assert report_reading.may(_chapter(), report) == ("edit", "")
    assert report_reading.may(_chapter(text=""), report) == ("write", "")
    assert report_reading.may(_chapter(locked=True), report)[1] == "locked by the author"
    assert report_reading.may(_chapter(kind="references", text=""), report)[0] == "nothing"
    # "Check the wording" stays editable; "needs update" is the app's to update first.
    assert report_reading.may(_chapter(), report, "review")[0] == "edit"
    allowed, why = report_reading.may(_chapter(), report, "rewrite")
    assert allowed == "nothing" and "Update report" in why


def test_an_open_question_to_the_author_closes_the_chapter_until_it_is_answered():
    from prism_lca.engine.report_store import text_version

    review = {"text_version": text_version("Words."), "questions": [{"id": "q-1", "question": "Which year?"}]}
    section = _chapter(ai_review=review)
    assert report_reading.may(section, {"sections": [section]})[0] == "nothing"
    assert report_reading.open_questions(section, {}) == [{"id": "q-1", "question": "Which year?"}]
    answered = {"answers": {"q-1": {"question": "Which year?", "answer": "2024"}}}
    assert report_reading.may(section, answered)[0] == "edit"
    # A reading of an older wording says nothing about the chapter as it stands.
    assert report_reading.may(_chapter(text="Other words.", ai_review=review), {})[0] == "edit"


def test_a_summarising_chapter_is_writable_once_a_chapter_it_reads_has_text():
    summary = {"id": "s0", "kind": "summary", "text": ""}
    results = {"id": "s1", "kind": "lcia", "text": ""}
    assert report_reading.may(summary, {"sections": [summary, results]})[0] == "nothing"
    results["text"] = "The variants are comparable."
    assert report_reading.may(summary, {"sections": [summary, results]})[0] == "write"


# ---- a chapter larger than one answer -------------------------------------------------------------


def _big_view() -> dict:
    return {
        "id": "s1", "kind": "lcia", "title": "Results", "state": "written", "may": "edit",
        "renders": [{"ref": f"{{{{ref:f-lcia-{i}}}}}", "kind": "figure", "rows": [["a", "1"]] * 5} for i in range(12)],
        "text": "t" * 900, "text_version": "v1", "printed": "p" * 900,
        "links": [{"token": f"{{{{results.{i}.score}}}}", "prints": "1.0"} for i in range(30)],
        "freshness": {"remedy": "none", "reports": []},
        "brief": {"assignment": "a" * 300, "comment_under_tables": True},
    }


def test_a_chapter_that_fits_is_answered_whole_and_says_nothing_is_left_out():
    from prism_lca.engine import report_portions

    view = _big_view()
    assert report_portions.portion(view, 10**6) == view


def test_an_oversized_chapter_comes_in_parts_and_names_the_calls_for_the_rest():
    from prism_lca.engine import report_portions

    view = _big_view()
    first = report_portions.portion(view, 3000)
    # The source and what stands under it first, then the printed text and the brief; the head always.
    assert first["text"] == view["text"] and first["freshness"] == view["freshness"]
    assert first["printed"] == view["printed"] and first["brief"] == view["brief"]
    assert first["title"] == "Results" and first["may"] == "edit"
    # A list fills what room is left and says where it goes on; what comes after it waits whole.
    shown = len(first["links"])
    assert 0 < shown < len(view["links"]) and first["links"] == view["links"][:shown]
    assert first["left_out"]["continues"] == {"part": "links", "part_from": shown, "left": f"{30 - shown} entries"}
    assert first["left_out"]["parts"] == ["renders"] and "renders" not in first
    how = first["left_out"]["how"]
    assert 'chapters=["s1"]' in how and f'parts=["links"], part_from={shown}' in how and 'parts=["renders"]' in how
    links = report_portions.portion(view, 3000, ["links"])
    assert links["links"] == view["links"] and "text" not in links and "left_out" not in links
    # In order: once a part has to wait, the ones after it wait whole, however small they are.
    tight = report_portions.portion(view, 1500)
    assert tight["left_out"]["parts"] == ["printed", "brief", "links", "renders"]


@pytest.mark.parametrize("part", ["links", "renders"])
def test_a_long_list_is_continued_to_its_end(part):
    from prism_lca.engine import report_portions

    view = _big_view()
    seen: list[dict] = []
    start = 0
    for _ in range(40):
        page = report_portions.portion(view, 600, [part], start)
        assert page[part], "every answer carries at least one entry"
        seen += page[part]
        if "left_out" not in page:
            break
        goes_on = page["left_out"]["continues"]
        left = len(view[part]) - len(seen)
        assert goes_on["part"] == part and goes_on["left"] == (f"{left} entries" if left > 1 else "1 entry")
        start = goes_on["part_from"]
        assert f'parts=["{part}"], part_from={start}' in page["left_out"]["how"]
    assert seen == view[part]


@pytest.mark.parametrize("part", ["text", "printed"])
def test_a_text_larger_than_one_answer_is_continued_at_paragraph_breaks(part):
    from prism_lca.engine import report_portions

    paragraphs = [f"Paragraph {i}. " + "word " * 300 for i in range(12)]
    view = {**_big_view(), part: "\n\n".join(paragraphs)}
    pieces: list[str] = []
    start = 0
    for _ in range(40):
        page = report_portions.portion(view, 4000, [part], start)
        pieces.append(page[part])
        if start:
            # A continuation says where it starts, and carries nothing that belongs to the first piece.
            assert page[f"{part}_from"] == start and "freshness" not in page
        if "left_out" not in page:
            break
        assert page["left_out"]["continues"]["part"] == part
        assert page[part].endswith("\n\n"), "cut between two paragraphs"
        start = page["left_out"]["continues"]["part_from"]
    assert "".join(pieces) == view[part] and len(pieces) > 2
    assert all(len(piece) < 6000 for piece in pieces)


def test_the_first_part_is_begun_even_when_nothing_fits():
    from prism_lca.engine import report_portions

    out = report_portions.portion(_big_view(), 100)
    assert out["text"] and out["left_out"]["parts"] == ["printed", "brief", "links", "renders"]


def test_parts_are_read_through_the_route_and_an_unknown_one_is_refused(client, token, study):
    _store_text(client, token, study, "contribution", CONTRIBUTION)
    answer = _read(client, token, chapters=["contribution"], parts=["links"])
    (only,) = answer["chapters"]
    assert len(only["links"]) == 4 and "text" not in only and "renders" not in only and "brief" not in only
    assert only["title"] == "Contribution analysis"
    # The report-wide brief travels with the briefs, not with a call for one part.
    assert "document" not in answer and "document" in _read(client, token, chapters=["contribution"])
    (paged,) = _read(client, token, chapters=["contribution"], parts=["renders"], part_from=2)["chapters"]
    (whole,) = _read(client, token, chapters=["contribution"])["chapters"]
    assert paged["renders"] == whole["renders"][2:]
    r = client.post(f"/api/v1/report/reading/{DB}/read", json={"parts": ["everything"]}, headers=token)
    assert r.status_code == 422 and r.json()["error"]["code"] == "report_part_unknown"
    assert "text, printed, brief, links, renders" in r.json()["error"]["hint"]


def test_a_chapter_larger_than_the_budget_is_cut_into_its_parts_by_the_read(client, token, study):
    _store_text(client, token, study, "contribution", CONTRIBUTION)
    report, data = report_pipeline.analysis_snapshot(DB, study["id"], report_pipeline.RenderRequest())
    out = report_reading.read(report, data, ["contribution"], budget=900)
    (chapter,) = out["chapters"]
    assert chapter["text"] == CONTRIBUTION and "left_out" in chapter
    assert set(chapter["left_out"]["parts"]) <= {"printed", "brief", "links", "renders"}


# ---- what a second reader of the code found -------------------------------------------------------


def test_an_answer_is_built_from_one_state_and_rebuilt_when_the_state_moved_under_it(monkeypatch):
    keys = iter([("k", 1), ("k", 2), ("k", 2), ("k", 2)])
    monkeypatch.setattr(report_wait, "ready_within", lambda database, rid, wait_s=0: None)
    monkeypatch.setattr(report_wait, "warm", lambda key: True)
    monkeypatch.setattr(report_wait, "state_key", lambda database, rid: next(keys))
    monkeypatch.setattr(report_pipeline, "analysis_snapshot", lambda database, rid, body: ({"id": rid}, {}))
    built: list[str] = []

    def answer(report, data, snapshot_id):
        built.append(snapshot_id)
        return {"snapshot_id": snapshot_id}

    waiting, out = report_wait.steadily(DB, "rep-1", 1.0, answer)
    # The first answer straddled a recalculation and was thrown away; the second names its own state.
    assert waiting is None and len(built) == 2 and built[0] != built[1]
    assert out == {"snapshot_id": built[1]}


def test_a_report_that_keeps_moving_is_answered_like_a_cold_one(monkeypatch):
    moving = iter(range(100))
    monkeypatch.setattr(report_wait, "ready_within", lambda database, rid, wait_s=0: None)
    monkeypatch.setattr(report_wait, "warm", lambda key: True)
    monkeypatch.setattr(report_wait, "state_key", lambda database, rid: ("k", next(moving)))
    monkeypatch.setattr(report_pipeline, "analysis_snapshot", lambda database, rid, body: ({}, {}))
    waiting, out = report_wait.steadily(DB, "rep-1", 1.0, lambda report, data, sid: {"never": "sent"})
    assert out is None and "changed" in waiting


def test_a_state_that_went_cold_between_the_wait_and_the_read_is_waited_for_again(monkeypatch):
    waits: list[int] = []
    monkeypatch.setattr(report_wait, "ready_within", lambda database, rid, wait_s=0: waits.append(1))
    monkeypatch.setattr(report_wait, "state_key", lambda database, rid: ("k", 1))
    warmth = iter([False, True])
    monkeypatch.setattr(report_wait, "warm", lambda key: next(warmth))
    monkeypatch.setattr(report_pipeline, "analysis_snapshot", lambda database, rid, body: ({}, {}))
    waiting, out = report_wait.steadily(DB, "rep-1", 1.0, lambda report, data, sid: {"ok": True})
    assert out == {"ok": True} and len(waits) == 2


def test_a_reference_to_a_figure_the_report_does_not_draw_is_reported_as_a_gap(client, token, study):
    sec = _section(study, "prose")
    # The chapter owns a radar, and a radar needs more than three indicators to be drawn: this report has two.
    r = client.post(
        f"/api/v1/report/one/{DB}/{study['id']}/sections/{sec['id']}", json={"figures": [{"kind": "radar"}]},
        headers=token,
    )
    assert r.status_code == 200, r.text
    label = f"f-section-{sec['id']}-0"
    ReportStore().update_section(DB, study["id"], sec["id"], {"text": "The profile is in {{ref:" + label + "}}."})
    (chapter,) = _read(client, token, chapters=[sec["id"]])["chapters"]
    (link,) = chapter["links"]
    assert link["missing"] is True and link["why"]
    assert link["target"]["printed"] is False and link["target"]["kind"] == "figure"
    own = next(r for r in chapter["renders"] if r.get("ref") == "{{ref:" + label + "}}")
    assert own["not_printed"] is True and "rows" not in own
    # A reference to something the report does print stays what it was.
    _store_text(client, token, study, "contribution", CONTRIBUTION)
    (contribution,) = _read(client, token, chapters=["contribution"])["chapters"]
    assert "missing" not in contribution["links"][2] and "printed" not in contribution["links"][2]["target"]


def test_a_generated_chapter_hands_over_the_sentences_it_prints(client, token, study):
    r = client.post(
        "/api/v1/study",
        json={"database": DB, "limitations": [{"text": "The glass recipe rests on **one** supplier statement."}]},
        headers=token,
    )
    assert r.status_code == 200, r.text
    (limitations,) = _read(client, token, chapters=["limitations"])["chapters"]
    assert limitations["state"] == "generated" and "text" not in limitations
    # The study's own limitation, read as words: the typesetter's markup is gone.
    assert "The glass recipe rests on one supplier statement." in limitations["printed"]
    # …and what the checks add by themselves stands beside it.
    assert "uncertainty" in limitations["printed"].lower()
    # Only its own blocks: the neighbouring chapters' sentences are not in it.
    (references,) = _read(client, token, chapters=["references"])["chapters"]
    assert "supplier statement" not in references.get("printed", "")


def _listed(client, token) -> dict:
    r = client.get(f"/api/v1/report/reading/{DB}", params={"judged": True}, headers=token)
    assert r.status_code == 200, r.text
    return r.json()["reports"][0]


def test_the_list_says_which_chapters_the_model_moved_under_once_the_numbers_are_there(client, token, project, faked):
    """The Report page marks such a chapter; a list that called it editable promised what the read
    then refused."""
    _written(client, token, MOVED)
    fresh = _listed(client, token)
    head = next(c for c in fresh["chapters"] if c["kind"] == "contribution")
    assert (head["freshness"], head["may"]) == ("none", "edit") and "freshness" not in fresh
    # A chapter without text has nothing the model could move under.
    assert all("freshness" not in c for c in fresh["chapters"] if c["state"] != "written")
    # The member the second half of the sentence is pinned to leaves the results.
    faked["data"] = {**THEN, "hotspots": [BOX]}
    head = next(c for c in _listed(client, token)["chapters"] if c["kind"] == "contribution")
    assert head["freshness"] == "rewrite" and head["may"] == "nothing" and "needs an update first" in head["why"]


def test_a_list_of_a_report_whose_numbers_are_not_in_memory_says_that_it_was_not_judged(client, token, project, faked, monkeypatch):
    _written(client, token, MOVED)
    monkeypatch.setattr(report_wait, "judgeable", lambda key: False)
    # …and it finds that out from the definitions the list has loaded anyway: one read of the store for
    # all reports, not one more per report (the file carries cover images and earlier wordings).
    asked: list[str] = []
    one = ReportStore.get
    monkeypatch.setattr(ReportStore, "get", lambda self, database, rid: asked.append(rid) or one(self, database, rid))
    cold = _listed(client, token)
    assert asked == []
    assert cold["freshness"].startswith("not computed") and 'action="read"' in cold["freshness"]
    head = next(c for c in cold["chapters"] if c["kind"] == "contribution")
    assert head["may"] == "edit" and "freshness" not in head
    # A caller that only looks a chapter up by name asks for no verdict, and gets neither it nor the note.
    plain = client.get(f"/api/v1/report/reading/{DB}", headers=token).json()["reports"][0]
    assert "freshness" not in plain and all("freshness" not in c for c in plain["chapters"])
