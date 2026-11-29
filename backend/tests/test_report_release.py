"""The export decides from the stored report whether a document is a draft.

The Report page used to count the chapters waiting for release and send `draft` along. A chapter that
changed after the page last looked — or any caller that is not that page — then exported a clean
document nobody had released. These tests export through the routes, on a real (tiny) model, and read
the stamp off the typeset sources.
"""
from __future__ import annotations

import base64
import io
import zipfile

import pytest
from test_report_snapshot_cache import _make, _seed

from prism_lca.engine import report_snapshot

DB = "pr"
TEXT = "The result is {{results.0.score}}."


@pytest.fixture(autouse=True)
def _clean_cache():
    report_snapshot.invalidate()
    yield
    report_snapshot.invalidate()


@pytest.fixture
def report(client, token, project):
    from prism_lca.engine.bootstrap import get_bd

    _seed(get_bd())
    return _make(client, token)


def _url(report) -> str:
    return f"/api/v1/report/one/{DB}/{report['id']}"


def _written(client, token, report, text: str = TEXT, kind: str = "prose") -> dict:
    """A chapter a model wrote — it waits for the author's release."""
    sec = client.post(f"{_url(report)}/sections", json={"kind": kind}, headers=token).json()
    r = client.post(
        f"{_url(report)}/sections/{sec['id']}/proposal",
        json={"text": text, "store": True, "model": "writer-x"},
        headers=token,
    )
    assert r.status_code == 200 and r.json()["stored"] is True, r.text
    return sec


def _approve(client, token, report) -> None:
    r = client.post(f"{_url(report)}/reviewed", json={}, headers=token)
    assert r.status_code == 200 and r.json()["marked"], r.text


def _stamped(client, token, report, **body) -> bool:
    """Whether the Typst project the export hands out stamps its pages."""
    r = client.post(f"{_url(report)}/bundle", json=body, headers=token)
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(r.json()["base64"]))) as zf:
        return "#set page(foreground:" in zf.read("main.typ").decode("utf-8")


def test_an_approved_current_report_exports_clean(client, token, report):
    _written(client, token, report)
    _approve(client, token, report)
    r = client.post(f"{_url(report)}/pdf", json={}, headers=token)
    assert r.status_code == 200, r.text
    assert r.json()["draft"] is False and base64.b64decode(r.json()["base64"])[:4] == b"%PDF"
    assert _stamped(client, token, report) is False


def test_a_report_nobody_wrote_with_a_model_needs_no_release(client, token, report):
    sec = client.post(f"{_url(report)}/sections", json={"kind": "prose"}, headers=token).json()
    client.post(f"{_url(report)}/sections/{sec['id']}", json={"kind": "prose", "text": "Written by hand."}, headers=token)
    r = client.post(f"{_url(report)}/pdf", json={}, headers=token)
    assert r.status_code == 200 and r.json()["draft"] is False, r.text


def test_a_chapter_waiting_for_release_refuses_the_export_and_names_it(client, token, report):
    _written(client, token, report)
    for route in ("pdf", "bundle"):
        r = client.post(f"{_url(report)}/{route}", json={}, headers=token)
        assert r.status_code == 409, r.text
        error = r.json()["error"]
        assert error["code"] == "report_release_pending" and "1 chapter(s)" in error["message"]
    # `draft` asks for the stamp; it is not the answer to the question the refusal asks.
    assert client.post(f"{_url(report)}/pdf", json={"draft": True}, headers=token).status_code == 409


def test_a_lapsed_release_exports_as_a_draft_whatever_the_request_says(client, token, report):
    sec = _written(client, token, report)
    _approve(client, token, report)
    assert _stamped(client, token, report) is False
    # The wording changes after the approval: the release no longer covers what is stored.
    r = client.post(
        f"{_url(report)}/sections/{sec['id']}", json={"kind": "prose", "text": TEXT + " It was edited since."}, headers=token
    )
    assert r.status_code == 200, r.text
    assert client.post(f"{_url(report)}/pdf", json={}, headers=token).status_code == 409
    # Exported anyway — and the request says nothing about a draft, or even denies it.
    pdf = client.post(f"{_url(report)}/pdf", json={"allow_review": True, "draft": False}, headers=token)
    assert pdf.status_code == 200 and pdf.json()["draft"] is True, pdf.text
    assert _stamped(client, token, report, allow_review=True, draft=False) is True
    # The log dates the document as what it was.
    log = client.get("/api/v1/model/audit", headers=token).json()
    assert "marked as a draft" in next(e["summary"] for e in log if e["action"] == "typeset_report")
    # Approved again, it is the finished document again.
    _approve(client, token, report)
    assert _stamped(client, token, report) is False


def test_an_export_with_gaps_is_a_draft_without_being_asked(client, token, report):
    sec = client.post(f"{_url(report)}/sections", json={"kind": "prose"}, headers=token).json()
    client.post(
        f"{_url(report)}/sections/{sec['id']}",
        json={"kind": "prose", "text": "A hole: {{results.7.score}}."},
        headers=token,
    )
    r = client.post(f"{_url(report)}/pdf", json={}, headers=token)
    assert r.status_code >= 400 and r.json()["error"]["code"] == "report_has_gaps", r.text
    assert _stamped(client, token, report, allow_gaps=True) is True
    assert client.post(f"{_url(report)}/pdf", json={"allow_gaps": True}, headers=token).json()["draft"] is True


def test_a_render_token_does_not_outlive_a_text_change(client, token, report):
    """`/sources` computes, the page draws the charts, `/pdf` spends the token. A chapter changed in
    between must not be typeset from the definition the token still holds."""
    sec = _written(client, token, report)
    _approve(client, token, report)
    first = client.post(f"{_url(report)}/sources", json={}, headers=token).json()
    assert "It was edited since" not in first["files"]["main.typ"]
    client.post(
        f"{_url(report)}/sections/{sec['id']}", json={"kind": "prose", "text": TEXT + " It was edited since."}, headers=token
    )
    # The old token: the export judges and typesets what is stored now.
    assert client.post(f"{_url(report)}/pdf", json={"render_token": first["render_token"]}, headers=token).status_code == 409
    r = client.post(f"{_url(report)}/bundle", json={"render_token": first["render_token"], "allow_review": True}, headers=token)
    assert r.status_code == 200, r.text
    with zipfile.ZipFile(io.BytesIO(base64.b64decode(r.json()["base64"]))) as zf:
        main = zf.read("main.typ").decode("utf-8")
    assert "It was edited since" in main and "#set page(foreground:" in main
    # A token minted after the change is spent as before.
    second = client.post(f"{_url(report)}/sources", json={}, headers=token).json()
    key = report_snapshot.preview_key(DB, report["id"])
    from prism_lca.engine.report_store import ReportStore

    stored = ReportStore().get(DB, report["id"])
    assert report_snapshot.spend_render_token(key, second["render_token"], {}, [], definition=stored) is not None
    assert report_snapshot.spend_render_token(key, first["render_token"], {}, [], definition=stored) is None


def test_the_row_and_the_export_read_one_judgement(client, token, report):
    """What the chapter list shows as waiting is what the export refuses over."""
    from prism_lca.engine import report_pipeline, report_release
    from prism_lca.engine.report_pipeline import RenderRequest

    _written(client, token, report)
    rows = client.post(f"{_url(report)}/staleness", json={}, headers=token).json()["chapters"]
    definition, data = report_pipeline.analysis_snapshot(DB, report["id"], RenderRequest())
    waiting = report_release.waiting(definition, data)
    assert [c["section_id"] for c in waiting] == [c["section_id"] for c in rows if c["review"] == "pending"]
    assert waiting[0]["reason"] == "never"


def test_charts_drawn_before_the_report_changed_are_not_typeset_beside_it(client, token, report):
    """The token is refused once the definition moved, and the numbers are computed afresh — but the
    charts in the request were drawn from the old definition. Typeset together they are a document of
    two states of the report: tables for the new amount, bars for the old."""
    first = client.post(f"{_url(report)}/sources", json={}, headers=token).json()
    r = client.post(f"{_url(report)}", json={"amount": 5}, headers=token)
    assert r.status_code == 200, r.text
    drawn = {"render_token": first["render_token"], "figures": {"lcia:t/gwp": "<svg/>"}}
    for route in ("pdf", "bundle"):
        r = client.post(f"{_url(report)}/{route}", json=drawn, headers=token)
        assert r.status_code == 409 and r.json()["error"]["code"] == "report_preview_stale", r.text
        assert "report changed since its charts were drawn" in r.json()["error"]["message"]
    # Without charts nothing can disagree: the export typesets the report as it is now.
    assert client.post(f"{_url(report)}/pdf", json={"render_token": first["render_token"]}, headers=token).status_code == 200
    # Charts drawn for the report as it stands go through.
    again = client.post(f"{_url(report)}/sources", json={}, headers=token).json()
    r = client.post(f"{_url(report)}/pdf", json={"render_token": again["render_token"], "figures": {}}, headers=token)
    assert r.status_code == 200, r.text


def test_a_model_that_moves_under_the_export_is_not_exported_as_released(client, token, report, monkeypatch):
    """The release is judged against today's figures, then the document is typeset. A parameter or model
    edit landing in between would put figures nobody released into a document without a draft stamp —
    and such an edit does not touch the report, so the report's own stamp cannot show it."""
    from prism_lca.engine import lca, report_pipeline

    _written(client, token, report)
    _approve(client, token, report)
    real = report_pipeline.document

    def edited_meanwhile(*args, **kwargs):
        lca.invalidate_lca_cache(model_change=True)  # whatever moved the model after the judgement
        return real(*args, **kwargs)

    monkeypatch.setattr(report_pipeline, "document", edited_meanwhile)
    r = client.post(f"{_url(report)}/pdf", json={}, headers=token)
    assert r.status_code == 409 and r.json()["error"]["code"] == "report_changed_during_export", r.text
    monkeypatch.setattr(report_pipeline, "document", real)
    # Asked again, the export judges the new state: the figures stand as released here, so it is clean.
    r = client.post(f"{_url(report)}/pdf", json={}, headers=token)
    assert r.status_code == 200 and r.json()["draft"] is False, r.text
