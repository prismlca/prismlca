"""The pilot wave and the precedents that follow it (orchestration/pilots.py, precedents.py): a run builds a
family's pilots first and waits; a person sees their models and the knowledge they wrote, and releases the
family or leaves it out; its followers then start as a copy of a released pilot and carry what the copy came
with — its assumptions, to adapt, and its knowledge uses.
"""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H, portfolio, products, run_import, xlsx
from test_orchestration_knowledge import read_all

from prism_lca.engine import reservation

ROWS = [
    ["S-1", "Shampoo Mild", "Kleen", "Hair care", 250, 2.99],
    ["S-2", "Shampoo Kids", "Kleen", "Hair care", 300, 3.49],
    ["S-3", "Shampoo Repair", "Kleen", "Hair care", 400, 3.99],
    ["S-4", "Shampoo Family", "Kleen", "Hair care", 1000, 5.99],
    ["H-1", "Hand soap Lemon", "Kleen", "Skin care", 300, 1.99],
    ["H-2", "Hand soap Mint", "Kleen", "Skin care", 300, 1.99],
    ["H-3", "Hand soap Rose", "Kleen", "Skin care", 500, 2.49],
]


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def _setup(client, **profile) -> tuple[str, dict[str, str]]:
    """A portfolio of two families. Its profile builds two pilots per family unless ``profile`` says otherwise:
    these tests follow a family's pilots past each other (a new profile builds one)."""
    pid = portfolio(client)
    run_import(client, pid, xlsx(ROWS))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    body = dict(cur["body"], background={"database": ""}, **{"pilots_per_family": 2, **profile})
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": body}, headers=H))
    by_name = {p["name"]: p["id"] for p in products(client, pid)}
    for family, prefix in (("Shampoo", "Shampoo"), ("Hand soap", "Hand soap")):
        _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                        json={"product_ids": [i for n, i in by_name.items() if n.startswith(prefix)],
                              "family": family, "state": "confirmed"}, headers=H))
    return pid, by_name


def _build(client, task, *, knowledge=None, assume=None, during=None) -> dict:
    """The task's model built and published as the worker would: model, binding, attempt, entries, finish."""
    name, birth = f"{task['product_name']} model", f"op-{task['id'][:12]}"
    _ok(client.post("/api/v1/databases/foreground", json={"name": name, "birth": birth}, headers=H))
    _ok(client.post(f"{API}/tasks/{task['id']}/bind", json={"lease": task["lease"], "database": name, "birth": birth},
                    headers=H))
    attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts",
                              json={"lease": task["lease"], "turn_id": f"t-{task['id'][:12]}", "chat_id": "c"},
                              headers=H))["id"]
    if knowledge:
        _ok(client.post(f"{API}/attempts/{attempt}/knowledge", json={"entry": knowledge, "shown": read_all()},
                        headers=H))
    if during:
        during(attempt)
    for a in assume or []:
        row = _ok(client.post(f"{API}/attempts/{attempt}/assumptions",
                              json={"target": {"kind": "process", "database": name, "code": a["code"]},
                                    "statement": a["statement"], "basis": "Label."}, headers=H))
        _ok(client.post(f"{API}/assumptions/{row['id']}/rendered", headers=H))
    _ok(client.post(f"{API}/attempts/{attempt}/finish",
                    json={"status": "done", "summary": "built", "self_score": 80,
                          "concerns": ["Two cap masses are stated."]}, headers=H))
    _ok(client.post(f"{API}/attempts/{attempt}/end", json={"outcome": "answered", "cost_usd": 0.4}, headers=H))
    _ok(client.post(f"{API}/tasks/{task['id']}/after-turn", json={"lease": task["lease"], "attempt_id": attempt},
                    headers=H))
    held = reservation.acquire("Autumn")
    try:
        _ok(client.post(f"{API}/tasks/{task['id']}/publish",
                        json={"lease": task["lease"], "attempt_id": attempt, "report": {"passed": True}},
                        headers={**H, "X-Prism-Reservation": held["token"]}))
    finally:
        reservation.release(held["token"])
    return {"database": name, "attempt": attempt}


def _take(client, run_id):
    return _ok(client.post(f"{API}/runs/{run_id}/next", headers=H))["task"]


def test_a_run_builds_its_pilots_first_waits_for_their_release_and_its_followers_start_from_them(client, project):
    pid, by_name = _setup(client)
    plan = _ok(client.post(f"{API}/portfolios/{pid}/runs/plan", json={"product_ids": list(by_name.values())},
                           headers=H))
    pilots = {p["product"] for p in plan["pilots"]}
    assert plan["followers"] == 3 and len(pilots) == 4 and plan["pilots_per_family"] == 2
    # The second pilot of a family comes from the other end of its sizes.
    assert "Shampoo Family" in pilots and "Hand soap Rose" in pilots

    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(by_name.values())},
                          headers=H))["run"]
    assert run["phase"] == "pilots"
    assert {t["product_name"] for t in run["tasks"] if t["role"] == "pilot"} == pilots
    built = {}
    while (task := _take(client, run["id"])) is not None:
        assert task["product_name"] in pilots  # only pilots while the wave is open
        family = "Shampoo" if task["product_name"].startswith("Shampoo") else "Hand soap"
        built[task["product_name"]] = _build(
            client, task,
            knowledge={"topic": f"{family} bottle material", "statement": "HDPE.", "basis": "Labels.",
                       "estimated": False} if task["product_name"] in ("Shampoo Family", "Hand soap Rose") else None,
            assume=[{"code": "p1", "statement": "The cap weighs 3 g."}])
    assert set(built) == pilots
    run = _ok(client.get(f"{API}/runs/{run['id']}", headers=H))
    assert run["state"] == "interrupted" and run["pause_rule"] == "pilots"
    assert run["pilots"] == {"total": 4, "built": 4, "families": 2, "released": 0,
                             "auto": 0, "held": 0, "automatic": False}  # the board's head
    # Resume is not the way on: the families wait for a person.
    refused = client.post(f"{API}/runs/{run['id']}/state", json={"to": "running"}, headers=H)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "run_pilots_waiting"

    # What a pilot's reviewer doubted about the run's settings, in the pilot's own chat.
    _ok(client.post("/api/v1/provenance/review", json={
        "database": built["Shampoo Family"]["database"], "chat": "c", "frame_tags": {"S1": "Goal"},
        "review": "[F1] The cap.\n[F2] Run settings: [S1] the goal promises more than the data carry"}, headers=H))

    # What the release shows: each family's pilots with their models, and the entries the pilots wrote.
    summary = _ok(client.get(f"{API}/runs/{run['id']}/pilots", headers=H))
    assert summary["waiting_for_release"] is True
    families = {f["family"]: f for f in summary["families"]}
    assert {p["product"] for p in families["Shampoo"]["pilots"]} == pilots & {n for n in by_name if "Shampoo" in n}
    assert [k["topic"] for k in families["Shampoo"]["knowledge"]] == ["Shampoo bottle material"]
    assert families["Shampoo"]["followers"] == 2 and families["Hand soap"]["followers"] == 1
    assert all(p["database"] and p["self_score"] == 80 for p in families["Shampoo"]["pilots"])
    # Also for a pilot put aside, which the scores leave out: so they come from the same finish as its score.
    assert all(p["concerns"] == ["Two cap masses are stated."] for p in families["Shampoo"]["pilots"])
    # Once for the run: the settings its pilots' reviewers doubted, and the pilots without a review to read.
    doubts = summary["setting_doubts"]
    assert (doubts["pilots"], doubts["read"], len(doubts["unread"])) == (4, 1, 3)
    assert [(s["name"], [p["product"] for p in s["pilots"]]) for s in doubts["settings"]] == [
        ("Goal", ["Shampoo Family"])]
    assert {u["why"] for u in doubts["unread"]} == {"no_review"}

    released = _ok(client.post(f"{API}/runs/{run['id']}/release", json={"decisions": [
        {"family": "Shampoo", "release": True, "playbook": "Model the bottle first, then the formulation."},
        {"family": "Hand soap", "release": False},
    ]}, headers=H))
    assert released["released"] == ["Shampoo"] and released["left_out"] == ["Hand soap"]
    states = {t["product_name"]: (t["role"], t["state"]) for t in released["tasks"]}
    assert states["Hand soap Lemon"][1] == "cancelled" or states["Hand soap Mint"][1] == "cancelled"
    assert released["state"] == "running" and released["phase"] == "series"
    assert _ok(client.get(f"{API}/runs/{run['id']}?tasks=false", headers=H))["pilots"]["released"] == 1
    entries = {e["topic"]: e for e in _ok(client.get(f"{API}/portfolios/{pid}/knowledge", headers=H))["entries"]}
    assert entries["Playbook"]["scope"]["family"] == "Shampoo" and entries["Shampoo bottle material"]["seen"]

    # A follower starts as a copy of the closest released pilot, decided once and kept.
    follower = _take(client, run["id"])
    assert follower["role"] == "follower" and follower["product_name"].startswith("Shampoo")
    start = _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H))
    assert start["strategy"] == "copy" and start["precedent"]["product"] in pilots
    assert _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H)) == start
    source = start["precedent"]["database"]
    name, birth = f"{follower['product_name']} model", "op-follower"
    _ok(client.post("/api/v1/databases/foreground/duplicate", json={"source": source, "name": name, "birth": birth},
                    headers=H))
    _ok(client.post(f"{API}/tasks/{follower['id']}/bind",
                    json={"lease": follower["lease"], "database": name, "birth": birth}, headers=H))
    took = _ok(client.post(f"{API}/tasks/{follower['id']}/inherit",
                           json={"lease": follower["lease"], "mapping": {"processes": {"p1": "p1-copy"}}}, headers=H))
    assert took["assumptions"] == 1
    again = _ok(client.post(f"{API}/tasks/{follower['id']}/inherit",
                            json={"lease": follower["lease"], "mapping": {"processes": {"p1": "p1-copy"}}}, headers=H))
    assert again["assumptions"] == 0  # idempotent
    rows = _ok(client.get(f"{API}/tasks/{follower['id']}/assumptions", headers=H))["assumptions"]
    (inherited,) = rows
    assert inherited["inherited_from"] and inherited["state"] == "pending"
    assert inherited["target"] == {"kind": "process", "database": name, "code": "p1-copy"}
    assert inherited["marker"] == inherited["inherited_from"] != inherited["id"]

    # The briefing names the role, the start and the precedent's records.
    brief = _ok(client.get(f"{API}/tasks/{follower['id']}/briefing", headers=H))
    assert brief["role"] == "follower" and brief["start"]["strategy"] == "copy"
    assert [a["statement"] for a in brief["start"]["precedent"]["assumptions"]] == ["The cap weighs 3 g."]
    assert brief["start"]["precedent"]["concerns"] == brief["copied_concerns"] == ["Two cap masses are stated."]

    # Adapting: the inherited assumption recorded again for this product settles it.
    attempt = _ok(client.post(f"{API}/tasks/{follower['id']}/attempts",
                              json={"lease": follower["lease"], "turn_id": "t-f", "chat_id": "cf"}, headers=H))["id"]
    row = _ok(client.post(f"{API}/attempts/{attempt}/assumptions",
                          json={"target": {"kind": "process", "database": name, "code": "p1-copy"},
                                "statement": "The cap weighs 4 g.", "basis": "Larger bottle.",
                                "adapts": inherited["marker"]}, headers=H))
    assert row["adapts"]["marker"] == inherited["marker"] and row["adapts"]["target"]["code"] == "p1-copy"
    _ok(client.post(f"{API}/assumptions/{row['id']}/rendered", headers=H))
    rows = {r["id"]: r for r in _ok(client.get(f"{API}/tasks/{follower['id']}/assumptions", headers=H))["assumptions"]}
    assert rows[inherited["id"]]["state"] == "rendered" and rows[inherited["id"]]["body"]["adapted_as"] == row["id"]
    bad = client.post(f"{API}/attempts/{attempt}/assumptions",
                      json={"target": {"kind": "process", "database": name, "code": "p1-copy"},
                            "statement": "x", "basis": "y", "adapts": "A-000000"}, headers=H)
    assert bad.status_code == 400 and "No assumption [A-000000]" in bad.json()["error"]["message"]


def test_a_follower_inherits_the_knowledge_its_copy_used_and_goes_stale_with_it(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    pilot = _take(client, run["id"])
    built = _build(client, pilot, knowledge={"topic": "Bottle material", "statement": "HDPE.", "basis": "Labels.",
                                             "estimated": False})
    assert _take(client, run["id"]) is None
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={}, headers=H))  # unnamed: released
    follower = _take(client, run["id"])
    assert _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H))["precedent"]["database"] == built["database"]
    _ok(client.post("/api/v1/databases/foreground/duplicate",
                    json={"source": built["database"], "name": "Copy", "birth": "op-copy"}, headers=H))
    _ok(client.post(f"{API}/tasks/{follower['id']}/bind",
                    json={"lease": follower["lease"], "database": "Copy", "birth": "op-copy"}, headers=H))
    assert _ok(client.post(f"{API}/tasks/{follower['id']}/inherit", json={"lease": follower["lease"]},
                           headers=H))["knowledge"] == 1
    detail = _ok(client.get(f"{API}/knowledge/K-0001", headers=H))
    assert {m["database"]: m["inherited"] for m in detail["models"]} == {built["database"]: 0, "Copy": 1}
    # A person corrects the entry: both models are named, the published pilot goes stale.
    corrected = _ok(client.post(f"{API}/knowledge/K-0001/replace",
                                json={"version": 1, "entry": {"statement": "PET."}, "reason": "Labels say PET."},
                                headers=H))
    assert {m["database"] for m in corrected["affected"]} == {built["database"], "Copy"}
    assert next(m for m in corrected["affected"] if m["database"] == built["database"])["state"] == "stale"
    # The follower's own precedents to read: the pilot, with what it assumed and used.
    precedents = _ok(client.get(f"{API}/tasks/{follower['id']}/precedents", headers=H))["precedents"]
    assert precedents == []  # the pilot is stale now: no longer a model to learn from


def test_without_pilots_or_with_released_families_a_run_starts_in_its_series(client, project):
    pid, by_name = _setup(client, pilots_per_family=0)
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(by_name.values())},
                          headers=H))["run"]
    assert run["phase"] == "series" and {t["role"] for t in run["tasks"]} == {"follower"}
    assert run["pilots"] == {"total": 0, "built": 0, "families": 0, "released": 0,
                             "auto": 0, "held": 0, "automatic": False}
    start = _ok(client.post(f"{API}/tasks/{run['tasks'][0]['id']}/start", headers=H))
    assert start["strategy"] == "new" and "no released pilot" in start["reason"]


def test_the_board_counts_the_pilots_without_a_family_as_one_released_family(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": [by_name["Hand soap Rose"]], "family": None, "state": "unclassifiable"},
                    headers=H))
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(by_name.values())},
                          headers=H))["run"]
    while (task := _take(client, run["id"])) is not None:
        _build(client, task)
    assert _ok(client.get(f"{API}/runs/{run['id']}?tasks=false", headers=H))["pilots"]["families"] == 3
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={}, headers=H))  # all released
    wave = _ok(client.get(f"{API}/runs/{run['id']}?tasks=false", headers=H))["pilots"]
    assert wave["families"] == wave["released"] == 3


def test_sharing_precedents_off_starts_every_follower_new(client, project):
    pid, by_name = _setup(client, pilots_per_family=1, share_precedents=False)
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    _build(client, _take(client, run["id"]))
    assert _take(client, run["id"]) is None
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={}, headers=H))
    follower = _take(client, run["id"])
    start = _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H))
    assert start == {"strategy": "new", "reason": "The profile shares no product's model with another."}
    assert _ok(client.get(f"{API}/tasks/{follower['id']}/precedents", headers=H))["precedents"] == []


@pytest.mark.parametrize(("field", "value"), [("pilots_per_family", 4), ("pilots_per_family", True),
                                              ("followers_start", "clone")])
def test_the_profile_bounds_the_pilot_and_precedent_settings(client, project, field, value):
    pid = portfolio(client)
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    r = client.post(f"{API}/portfolios/{pid}/profile",
                    json={"body": dict(cur["body"], background={"database": ""}, **{field: value})}, headers=H)
    assert r.status_code == 400 and r.json()["error"]["code"] == "profile_invalid"


@pytest.mark.parametrize("marked", [True, False], ids=["marked", "run from before the mark"])
def test_followers_of_released_families_work_in_the_wave_and_the_release_names_only_families_with_pilots(
        client, project, marked):
    """A follower's plan says whether the wave may take it; a run from before that mark looks it up instead."""
    import json

    from prism_lca.orchestration import store
    pid, by_name = _setup(client, pilots_per_family=1)
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    first = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    _build(client, _take(client, first["id"]))
    assert _take(client, first["id"]) is None
    _ok(client.post(f"{API}/runs/{first['id']}/release", json={}, headers=H))
    _ok(client.post(f"{API}/runs/{first['id']}/state", json={"to": "cancelled"}, headers=H))

    # A later run: Shampoo is released, Hand soap new. Its pilot goes first; Shampoo's followers need no
    # release and work in the wave, Hand soap's wait.
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(by_name.values())},
                          headers=H))["run"]
    assert run["phase"] == "pilots"
    with store.writing() as conn:
        plans = {r["id"]: json.loads(r["plan"]) for r in conn.execute(
            "SELECT id, plan FROM task WHERE run_id = ? AND role = 'follower'", (run["id"],))}
        names = {t["id"]: t["product_name"] for t in run["tasks"]}
        assert {(names[i].startswith("Shampoo"), p["wave"]) for i, p in plans.items()} == {(True, True), (False, False)}
        if not marked:
            for i, p in plans.items():
                conn.execute("UPDATE task SET plan = ? WHERE id = ?", (json.dumps({k: v for k, v in p.items()
                                                                                    if k != "wave"}), i))
    taken = []
    while (task := _take(client, run["id"])) is not None:
        taken.append((task["role"], task["product_name"]))
        _build(client, task)
    assert taken[0][0] == "pilot" and taken[0][1].startswith("Hand soap")
    # The Shampoo pilot of the first run is ready for review, so not in this run: its three others follow.
    assert len(taken) == 4 and all(r == "follower" and n.startswith("Shampoo") for r, n in taken[1:])
    run = _ok(client.get(f"{API}/runs/{run['id']}", headers=H))
    assert run["pause_rule"] == "pilots" and run["waiting_for_release"] is True
    summary = _ok(client.get(f"{API}/runs/{run['id']}/pilots", headers=H))
    assert [f["family"] for f in summary["families"]] == ["Hand soap"]
    # Leaving out the one family with pilots starts nothing: Shampoo is not part of the release.
    out = _ok(client.post(f"{API}/runs/{run['id']}/release",
                          json={"decisions": [{"family": "Hand soap", "release": False}]}, headers=H))
    assert out["released"] == [] and out["left_out"] == ["Hand soap"]
    assert _take(client, run["id"]) is None


def test_the_release_lists_an_entry_under_the_family_of_the_pilot_that_wrote_it(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(by_name.values())},
                          headers=H))["run"]
    while (task := _take(client, run["id"])) is not None:
        # The Shampoo pilot widens its entry to every family: it still came from Shampoo's pilot.
        shampoo = task["product_name"].startswith("Shampoo")
        built = _build(client, task, knowledge={"topic": "Mixing electricity", "statement": "0.05 kWh per kg.",
                                                "basis": "Plant data.", "estimated": True, "scope": {"family": "all"}}
                       if shampoo else None)
        if shampoo:
            for leg in ("main", "review"):
                _ok(client.post(f"{API}/attempts/{built['attempt']}/ledger", headers=H, json={
                    "request_id": f"r-{leg}", "leg": leg, "model": "sonnet", "cost_usd": 0.2, "prompt": 120_000,
                    "cached": 100_000, "completion": 3_000}))
    summary = _ok(client.get(f"{API}/runs/{run['id']}/pilots", headers=H))
    families = {f["family"]: f for f in summary["families"]}
    assert set(families) == {"Hand soap", "Shampoo"}  # no family of its own for an entry
    assert [k["topic"] for k in families["Shampoo"]["knowledge"]] == ["Mixing electricity"]
    assert families["Hand soap"]["knowledge"] == []
    # The worker's own requests, for the forecast to price again under the followers' model.
    (pilot,) = families["Shampoo"]["pilots"]
    assert pilot["models"] == ["sonnet"] and pilot["main_requests"] == [
        {"model": "sonnet", "prompt": 120_000, "cached": 100_000, "completion": 3_000, "cost_usd": 0.2}]
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={"decisions": [
        {"family": "Shampoo", "release": True}, {"family": "Hand soap", "release": False}]}, headers=H))
    (entry,) = _ok(client.get(f"{API}/portfolios/{pid}/knowledge", headers=H))["entries"]
    assert entry["seen"] is True


def test_the_release_shows_a_pilots_correction_and_forecasts_with_the_runs_own_profile(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    _ok(client.post(f"{API}/portfolios/{pid}/knowledge", headers=H, json={"entry": {
        "topic": "Shampoo bottle material", "statement": "HDPE.", "basis": "Earlier study.", "estimated": False,
        "scope": {"family": "Shampoo"}}}))
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    # Changed after the run was created: the run's workers still read the profile it was created with.
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile", headers=H,
                    json={"body": dict(cur["body"], roles={"follower": "a-cheaper-model"})}))
    _build(client, _take(client, run["id"]), during=lambda attempt: _ok(client.post(
        f"{API}/attempts/{attempt}/knowledge/K-0001/replace", headers=H,
        json={"version": 1, "entry": {"statement": "PET."}, "reason": "The label says PET.", "shown": read_all()})))
    summary = _ok(client.get(f"{API}/runs/{run['id']}/pilots", headers=H))
    (family,) = summary["families"]
    # A person's entry the pilot corrected is new from the pilot: it shows at the release.
    assert [(k["id"], k["version"]) for k in family["knowledge"]] == [("K-0001", 2)]
    assert summary["roles"].get("follower") != "a-cheaper-model"


def test_a_follower_not_built_yet_starts_again_when_its_precedent_is_gone_and_keeps_its_runs_family(client, project):
    from prism_lca.orchestration import store

    pid, by_name = _setup(client, pilots_per_family=1)
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    _build(client, _take(client, run["id"]))
    assert _take(client, run["id"]) is None
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={}, headers=H))
    follower = _take(client, run["id"])
    start = _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H))
    assert start["strategy"] == "copy"
    # Deleted while the run paused, before the copy was made: not copied by a name another model may take.
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'deleted' WHERE id = ?", (start["precedent"]["binding_id"],))
    again = _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H))
    assert again["strategy"] == "new" and "precedent" not in again
    # Moved to another family meanwhile: this run builds it in the family it was planned in.
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide", headers=H,
                    json={"product_ids": [follower["product_id"]], "family": "Hand soap", "state": "confirmed"}))
    brief = _ok(client.get(f"{API}/tasks/{follower['id']}/briefing", headers=H))
    assert brief["family"]["key"] == "Shampoo"


def test_a_copy_made_before_its_precedent_went_keeps_its_start(client, project):
    from prism_lca.orchestration import store

    pid, by_name = _setup(client, pilots_per_family=1)
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    _build(client, _take(client, run["id"]))
    assert _take(client, run["id"]) is None
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={}, headers=H))
    follower = _take(client, run["id"])
    start = _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H))
    # Copied, then stopped before the bind; the precedent goes meanwhile.
    target = {"name": "Follower copy", "birth": "op-made", "copy_of": start["precedent"]["database"]}
    _ok(client.post(f"{API}/tasks/{follower['id']}/operations", json={"kind": "provision", "target": target},
                    headers=H))
    _ok(client.post("/api/v1/databases/foreground/duplicate", headers=H,
                    json={"source": start["precedent"]["database"], "name": "Follower copy", "birth": "op-made"}))
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'deleted' WHERE id = ?", (start["precedent"]["binding_id"],))
    # What it inherits is what it came from.
    assert _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H)) == start


@pytest.mark.parametrize("how", ["pause", "restart"])
def test_a_run_halted_as_its_last_pilot_ended_waits_for_the_release_not_for_resume(client, project, how):
    from prism_lca.orchestration import runs

    pid, by_name = _setup(client, pilots_per_family=1)
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    _build(client, _take(client, run["id"]))  # the last pilot is done; no next was asked for yet
    if how == "pause":
        _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "interrupted"}, headers=H))
    else:
        runs.sweep_after_restart()
    run = _ok(client.get(f"{API}/runs/{run['id']}", headers=H))
    assert run["state"] == "interrupted" and run["pause_rule"] == "pilots" and run["waiting_for_release"]
    assert "release their families" in run["note"]


def test_a_follower_copies_its_precedent_by_its_current_name_and_inherits_the_versions_of_its_copy(client, project):
    from prism_lca.orchestration import knowledge, store

    pid, by_name = _setup(client, pilots_per_family=1)
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    built = _build(client, _take(client, run["id"]),
                   knowledge={"topic": "Bottle material", "statement": "HDPE.", "basis": "Labels.",
                              "estimated": False})
    assert _take(client, run["id"]) is None
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={}, headers=H))
    follower = _take(client, run["id"])
    assert _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H))["precedent"]["database"] == \
        built["database"]

    # The precedent renamed while the run waited: the plan, and so the briefing, name it as it is now.
    _ok(client.post("/api/v1/databases/foreground/rename",
                    json={"database": built["database"], "name": "Pilot renamed"}, headers=H))
    assert _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H))["precedent"]["database"] == \
        "Pilot renamed"
    assert _ok(client.get(f"{API}/tasks/{follower['id']}/briefing", headers=H))["start"]["precedent"][
        "database"] == "Pilot renamed"

    # Copied (the step journaled first), then interrupted; meanwhile the precedent is rebuilt on v2.
    _ok(client.post(f"{API}/tasks/{follower['id']}/operations",
                    json={"kind": "provision", "target": {"name": "Copy", "birth": "op-copy", "copy_of": "x"}},
                    headers=H))
    _ok(client.post("/api/v1/databases/foreground/duplicate",
                    json={"source": "Pilot renamed", "name": "Copy", "birth": "op-copy"}, headers=H))
    _ok(client.post(f"{API}/tasks/{follower['id']}/bind",
                    json={"lease": follower["lease"], "database": "Copy", "birth": "op-copy"}, headers=H))
    _ok(client.post(f"{API}/knowledge/K-0001/replace",
                    json={"version": 1, "entry": {"statement": "PET."}, "reason": "Labels say PET."}, headers=H))
    with store.writing() as conn:
        pilot_binding = conn.execute("SELECT id FROM binding WHERE database = 'Pilot renamed'").fetchone()[0]
        knowledge.apply(conn, "K-0001", 2, pilot_binding, "t", "a", "rebuilt")
    _ok(client.post(f"{API}/tasks/{follower['id']}/inherit", json={"lease": follower["lease"]}, headers=H))
    models = {m["database"]: m["version"] for m in _ok(client.get(f"{API}/knowledge/K-0001", headers=H))["models"]}
    assert models == {"Pilot renamed": 2, "Copy": 1}  # the copy holds what the precedent was when copied


def test_a_followers_briefing_leads_with_the_playbook_however_many_entries_its_family_has(client, project):
    """The playbook is written at the release, after the pilots' entries: as the family's newest entry it would be
    the one the briefing's limit cuts off. A search with a query still ranks by the query."""
    pid, by_name = _setup(client, pilots_per_family=1)
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    topics = ["Bottle", "Closure", "Label", "Formulation", "Water", "Surfactant", "Fragrance", "Preservative",
              "Transport", "Pallet", "Carton", "Electricity", "Wastewater", "Disposal"]

    def entries(attempt):
        for topic in topics:
            _ok(client.post(f"{API}/attempts/{attempt}/knowledge", json={"entry": {
                "topic": topic, "statement": "As the pilot found it.", "basis": "Labels.", "estimated": False},
                "shown": read_all()}, headers=H))

    _build(client, _take(client, run["id"]), during=entries)
    assert _take(client, run["id"]) is None
    _ok(client.post(f"{API}/runs/{run['id']}/release",
                    json={"decisions": [{"family": "Shampoo", "playbook": "Model the bottle first."}]}, headers=H))
    follower = _take(client, run["id"])
    brief = _ok(client.get(f"{API}/tasks/{follower['id']}/briefing", headers=H))
    assert [k["topic"] for k in brief["knowledge"]] == ["Playbook", *topics[:11]]
    found = _ok(client.get(f"{API}/tasks/{follower['id']}/knowledge", params={"query": "bottle"}, headers=H))
    assert [k["topic"] for k in found["entries"]] == ["Bottle", "Playbook"]


def test_a_refill_with_the_same_recipe_is_not_the_second_pilot(monkeypatch):
    """The far end of the sizes is often the first pilot's own refill pack: the same recipe built twice."""
    from prism_lca.orchestration import pilots

    monkeypatch.setattr(pilots, "released_families", lambda conn, pid, automatic: set())

    def soap(pid, litres, ingredients):
        return {"id": pid, "family": "Liquid soap",
                "fields": {"volume": {"value": litres, "unit": "l"}, "ingredients": ingredients, "brand": "Kleen"}}

    milk = "Aqua, Sodium Laureth Sulfate, Glycerin, Lactose"
    members = [soap("milk", 0.5, milk), soap("milk-refill", 1.0, f"  {milk.upper().replace(', ', ' ,')} ;"), soap("lemon", 0.3, "Aqua, Citric Acid"),
               soap("rose", 0.4, "Aqua, Parfum")]
    roles = pilots.plan_roles(None, "pf", members, {"pilots_per_family": 2})
    assert {k for k, v in roles.items() if v["role"] == "pilot"} == {"milk", "lemon"}

    # With nothing else to learn from, the refill is a pilot after all.
    roles = pilots.plan_roles(None, "pf", members[:2], {"pilots_per_family": 2})
    assert {k for k, v in roles.items() if v["role"] == "pilot"} == {"milk", "milk-refill"}
    # Without a known recipe the sizes decide, as before.
    plain = [dict(m, fields={k: v for k, v in m["fields"].items() if k != "ingredients"}) for m in members]
    roles = pilots.plan_roles(None, "pf", plain, {"pilots_per_family": 2})
    assert {k for k, v in roles.items() if v["role"] == "pilot"} == {"milk", "milk-refill"}


def test_a_run_goes_by_proposed_families_as_by_confirmed_ones(client, project):
    """A family the model proposed is in use at once: confirming it only marks it, so the plan and the run's
    pilots and followers are the same either way (the classification bar says so)."""
    seen = {}
    for confirm in (False, True):
        pid = portfolio(client, f"Families {'confirmed' if confirm else 'proposed'}")
        run_import(client, pid, xlsx(ROWS))
        cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
        _ok(client.post(f"{API}/portfolios/{pid}/profile",
                        json={"body": dict(cur["body"], background={"database": ""}, pilots_per_family=2)}, headers=H))
        waiting = _ok(client.get(f"{API}/portfolios/{pid}/classify/pending", headers=H))["items"]
        _ok(client.post(f"{API}/portfolios/{pid}/classify/apply", json={"decisions": [
            {"product_id": i["product_id"], "family": "Shampoo" if i["name"].startswith("Shampoo") else "Hand soap"}
            for i in waiting]}, headers=H))
        if confirm:
            _ok(client.post(f"{API}/portfolios/{pid}/classify/confirm", json={"product_ids": None}, headers=H))
        listed = products(client, pid)
        assert {p["classification"] for p in listed} == {"confirmed" if confirm else "proposed"}
        ids = [p["id"] for p in listed]
        plan = _ok(client.post(f"{API}/portfolios/{pid}/runs/plan", json={"product_ids": ids}, headers=H))
        run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids}, headers=H))["run"]
        seen[confirm] = (sorted(p["product"] for p in plan["pilots"]), plan["followers"],
                         sorted((t["product_name"], t["role"], t["family"]) for t in run["tasks"]))
    assert seen[False] == seen[True]
    assert seen[False][1] == 3 and {f for _, _, f in seen[False][2]} == {"Shampoo", "Hand soap"}


def test_a_follower_discards_its_copy_with_the_reason_and_builds_anew(client, project):
    from prism_lca.orchestration import store

    pid, by_name = _setup(client, pilots_per_family=1)
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    pilot = _take(client, run["id"])
    assert _ok(client.get(f"{API}/tasks/{pilot['id']}/briefing", headers=H))["copied_concerns"] == []
    built = _build(client, pilot, assume=[{"code": "p1", "statement": "The cap weighs 3 g."}],
                   knowledge={"topic": "Bottle material", "statement": "HDPE.", "basis": "Labels.",
                              "estimated": False})
    assert _take(client, run["id"]) is None
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={}, headers=H))
    follower = _take(client, run["id"])
    start = _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H))

    def copied() -> list[str]:
        return _ok(client.get(f"{API}/tasks/{follower['id']}/briefing", headers=H))["copied_concerns"]

    # The first briefing is read before the copy is made.
    assert copied() == ["Two cap masses are stated."]
    _ok(client.post("/api/v1/databases/foreground/duplicate",
                    json={"source": built["database"], "name": "Copy", "birth": "op-copy"}, headers=H))
    _ok(client.post(f"{API}/tasks/{follower['id']}/bind",
                    json={"lease": follower["lease"], "database": "Copy", "birth": "op-copy"}, headers=H))
    assert copied() == ["Two cap masses are stated."]  # bound, and what it came with not recorded yet
    _ok(client.post(f"{API}/tasks/{follower['id']}/inherit",
                    json={"lease": follower["lease"], "mapping": {"processes": {"p1": "p1-copy"}}}, headers=H))
    # The original is revised since and its concern gone; the copy still holds what it was made from.
    with store.writing() as conn:
        conn.execute("UPDATE attempt SET finish = json_set(finish, '$.concerns', json('[]')) WHERE id = ?",
                     (built["attempt"],))
    assert copied() == ["Two cap masses are stated."]
    attempt = _ok(client.post(f"{API}/tasks/{follower['id']}/attempts",
                              json={"lease": follower["lease"], "turn_id": "t-f", "chat_id": "cf"}, headers=H))["id"]
    url = f"{API}/tasks/{follower['id']}/discard-copy"

    no_reason = client.post(url, json={"attempt_id": attempt, "reason": "  "}, headers=H)
    assert no_reason.status_code == 400 and no_reason.json()["error"]["code"] == "discard_invalid"
    why = "Five of its seven inputs are for a liquid shampoo; this is a solid bar."
    # The main process asks first — which records nothing yet but marks the model index stale —, then empties the
    # model, then has the discard recorded, which marks the index again.
    def fresh_index() -> None:
        with store.writing() as conn:
            conn.execute("INSERT OR REPLACE INTO idx_model (model, fingerprint, stale, indexed_at) "
                         "VALUES ('Copy', 'f', 0, 't')")

    def stale() -> int:
        with store.reading() as conn:
            return conn.execute("SELECT stale FROM idx_model WHERE model = 'Copy'").fetchone()["stale"]

    fresh_index()
    may = _ok(client.post(url, json={"attempt_id": attempt, "reason": why, "check": True}, headers=H))
    assert (may["database"], may["already"], stale()) == ("Copy", False, 1)
    (row,) = _ok(client.get(f"{API}/tasks/{follower['id']}/assumptions", headers=H))["assumptions"]
    assert row["state"] == "pending" and "dropped" not in row["body"]
    _ok(client.post("/api/v1/model/empty", json={"database": "Copy", "source": "ai"}, headers=H))
    fresh_index()
    out = _ok(client.post(url, json={"attempt_id": attempt, "reason": why}, headers=H))
    assert (out["database"], out["assumptions"], out["knowledge"], out["already"]) == ("Copy", 1, 1, False)
    assert stale() == 1
    # The inherited assumption is dropped with the reason and no longer waits to be adapted.
    (row,) = _ok(client.get(f"{API}/tasks/{follower['id']}/assumptions", headers=H))["assumptions"]
    assert row["state"] == "rendered" and row["body"]["dropped"] == f"The copy was discarded: {why}"
    # The knowledge the copy carried is no longer on record as the follower's.
    detail = _ok(client.get(f"{API}/knowledge/K-0001", headers=H))
    assert [m["database"] for m in detail["models"]] == [built["database"]]
    # The start is new from now on, with the same model to read; a later attempt is briefed that way.
    now = _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H))
    assert now["strategy"] == "new" and now["precedent"] == start["precedent"]
    assert now["discarded"]["reason"] == why and now["discarded"]["from"] == built["database"]
    assert _ok(client.get(f"{API}/tasks/{follower['id']}/briefing", headers=H))["start"]["strategy"] == "new"
    assert copied() == []  # nothing of the copied model is left to doubt
    # Asked again (its answer lost, or the emptying failed): the same model, nothing recorded twice.
    again = _ok(client.post(url, json={"attempt_id": attempt, "reason": why}, headers=H))
    assert again["already"] is True and again["database"] == "Copy"

    # The review list counts it and shows the reason.
    _ok(client.post(f"{API}/attempts/{attempt}/finish",
                    json={"status": "done", "summary": "built", "self_score": 70}, headers=H))
    _ok(client.post(f"{API}/attempts/{attempt}/end", json={"outcome": "answered", "cost_usd": 0.4}, headers=H))
    _ok(client.post(f"{API}/tasks/{follower['id']}/after-turn",
                    json={"lease": follower["lease"], "attempt_id": attempt}, headers=H))
    held = reservation.acquire("Autumn")
    try:
        _ok(client.post(f"{API}/tasks/{follower['id']}/publish",
                        json={"lease": follower["lease"], "attempt_id": attempt, "report": {"passed": True}},
                        headers={**H, "X-Prism-Reservation": held["token"]}))
    finally:
        reservation.release(held["token"])
    reasons = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"][follower["product_id"]]["reasons"]
    (line,) = [r for r in reasons if r["signal"] == "run"]
    assert line["points"] == 25 and why in line["detail"] and built["database"] in line["detail"]
    assert _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"][follower["product_id"]]["light"] != "green"
    # Finished by another task later (a new run continues the model): the discard still counts.
    with store.writing() as conn:
        conn.execute("UPDATE binding SET task_id = NULL WHERE database = 'Copy'")
    reasons = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"][follower["product_id"]]["reasons"]
    assert [r["points"] for r in reasons if r["signal"] == "run"] == [25]
    # Accepted since: a later publication no longer carries it.
    with store.writing() as conn:
        conn.execute("UPDATE binding SET accepted_at = '2999-01-01T00:00:00Z' WHERE database = 'Copy'")
    reasons = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"][follower["product_id"]]["reasons"]
    assert [r for r in reasons if r["signal"] == "run"] == []


def test_only_a_running_attempt_of_a_copied_model_discards_it(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    pilot = _take(client, run["id"])
    built = _build(client, pilot)
    # A pilot starts new: there is no copy to discard, and its attempt has ended anyway.
    ended = client.post(f"{API}/tasks/{pilot['id']}/discard-copy",
                        json={"attempt_id": built["attempt"], "reason": "r"}, headers=H)
    assert ended.status_code == 409 and ended.json()["error"]["code"] == "attempt_ended"
    assert _take(client, run["id"]) is None
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={}, headers=H))
    follower = _take(client, run["id"])
    attempt = _ok(client.post(f"{API}/tasks/{follower['id']}/attempts",
                              json={"lease": follower["lease"], "turn_id": "t-g", "chat_id": "cg"}, headers=H))["id"]
    # Not bound to a copy yet: nothing to discard.
    refused = client.post(f"{API}/tasks/{follower['id']}/discard-copy", json={"attempt_id": attempt, "reason": "r"},
                          headers=H)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "discard_invalid"
    other = client.post(f"{API}/tasks/{pilot['id']}/discard-copy", json={"attempt_id": attempt, "reason": "r"},
                        headers=H)
    assert other.status_code == 404
