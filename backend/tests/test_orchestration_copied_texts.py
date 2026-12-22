"""What a follower's copy still says word for word as its original (orchestration/copied_texts.py): the sentences
its worker is shown before the first review."""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H
from test_orchestration_pilots import _build, _ok, _setup, _take

from prism_lca.engine import reservation
from prism_lca.orchestration.copied_texts import sentences


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def test_sentences_leave_out_the_blocks_of_assumptions_and_pieces_that_say_nothing():
    text = "One filled bottle.  Heat from\tgas; n/a.\n[A-0a1b2c] The cap weighs 3 g. Basis: a scale.\nOne filled bottle."
    assert sentences(text) == ["One filled bottle.", "Heat from gas;"]
    assert sentences(None) == [] and sentences("") == []


def _texts(client, task) -> dict:
    return _ok(client.get(f"{API}/tasks/{task['id']}/copied-texts", headers=H))


def test_a_copy_lists_what_it_kept_and_not_what_was_rewritten(client, project):
    pid, by_name = _setup(client, pilots_per_family=1, purpose="One goal for all.")
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    pilot = _take(client, run["id"])
    built = f"{pilot['product_name']} model"
    uid = ""

    def write(_attempt) -> None:
        nonlocal uid
        for name in ("Cap", "Filling"):
            _ok(client.post("/api/v1/model/activities", json={"database": built, "name": name}, headers=H))
        codes = {x["name"]: x["code"] for x in _ok(client.get(f"/api/v1/model/activities/{built}", headers=H))}
        cap, fill = codes["Cap"], codes["Filling"]
        _ok(client.post("/api/v1/model/activities/fields", headers=H, json={
            "database": built, "code": fill, "comment": "One filled bottle. Holds 250 ml.\n[A-0a1b2c] Filled by hand."}))
        _ok(client.post("/api/v1/model/exchanges", headers=H, json={
            "activity_database": built, "activity_code": fill, "input_database": built, "input_code": cap,
            "amount": 1, "type": "technosphere"}))
        detail = _ok(client.get(f"/api/v1/model/activity?database={built}&code={fill}", headers=H))
        uid = next(e["uid"] for e in detail["exchanges"] if e["type"] == "technosphere")
        _ok(client.post("/api/v1/model/exchanges/comment", headers=H, json={
            "activity_database": built, "activity_code": fill, "uid": uid, "comment": "A flip-top cap."}))
        _ok(client.post("/api/v1/params", headers=H, json={"database": built, "name": "m_cap", "amount": 3,
                                                           "description": "Mass of the cap."}))
        _ok(client.post("/api/v1/study", headers=H, json={"database": built, "goal": "One goal for all.", "geography": "Sold in Austria.",
                                                          "limitations": [{"text": "The cap is a proxy."}]}))

    assert _build(client, pilot, during=write)["database"] == built
    assert _texts(client, pilot) == {"original": None, "texts": []}  # a pilot is no copy
    assert _take(client, run["id"]) is None  # the run waits for its pilot's release
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={"decisions": []}, headers=H))
    follower = _take(client, run["id"])
    assert _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H))["strategy"] == "copy"
    _ok(client.post("/api/v1/databases/foreground/duplicate",
                    json={"source": built, "name": "Copy", "birth": "op-copy"}, headers=H))
    _ok(client.post(f"{API}/tasks/{follower['id']}/bind",
                    json={"lease": follower["lease"], "database": "Copy", "birth": "op-copy"}, headers=H))
    codes = {a["name"]: a["code"] for a in _ok(client.get("/api/v1/model/activities/Copy", headers=H))}
    # The worker put the new figure in and kept the sentence beside it.
    _ok(client.post("/api/v1/model/activities/fields", headers=H, json={
        "database": "Copy", "code": codes["Filling"], "comment": "One filled bottle. Holds 500 ml."}))
    got = _texts(client, follower)
    assert got["original"] == built
    said = {(t["kind"], t["name"]): t for t in got["texts"]}
    assert {k: t["sentences"] for k, t in said.items()} == {
        ("process", "Filling"): ["One filled bottle."],
        ("exchange", "Cap"): ["A flip-top cap."],
        ("parameter", "m_cap"): ["Mass of the cap."],
        ("study", "limitations"): ["The cap is a proxy."],
        # The profile states a goal and no country of sale, so this one came with the copy.
        ("study", "geography"): ["Sold in Austria."],
    }
    place = said["exchange", "Cap"]
    assert place["process"] == "Filling" and place["code"] == codes["Filling"] and place["exchange"] not in (None, uid)
    # The original renamed is still found; deleted, there is nothing to compare with.
    _ok(client.post("/api/v1/databases/foreground/rename", json={"database": built, "name": "Pilot renamed"}, headers=H))
    assert _texts(client, follower) == {**got, "original": "Pilot renamed"}
    _ok(client.post("/api/v1/databases/foreground/delete", json={"database": "Pilot renamed"}, headers=H))
    assert _texts(client, follower) == {"original": None, "texts": []}
