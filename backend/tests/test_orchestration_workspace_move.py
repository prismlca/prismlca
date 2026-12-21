"""Moving a workspace to a second computer of one's own: a workspace backup written here, restored there.

The orchestration data lives inside the workspace folder (``prism_meta/orchestration/``), so the backup takes it
along with nothing of its own. These tests are the proof that it arrives as it left — the portfolio with its
products, runs, costs and releases, each model's binding, and what a person accepted — and that a model accepted
here is still, by its fingerprint, the model accepted there, so the move sends nothing back for review.
"""
from __future__ import annotations

import maintenance_model
from test_orchestration_import import API, H, portfolio, products, run_import, xlsx
from test_orchestration_review import _binding, _end, _ok, _publish, _signals, _start

from prism_lca.engine.bootstrap import get_bd

# What opening a workspace changes in its records: a run that was working when the backup was taken is
# interrupted, with the tasks it still had queued (runs.sweep_after_restart) — as the app start does.
SWEPT = {"run": {"state", "pause_rule", "note", "updated_at"}, "task": {"state", "updated_at"}}


def _accepted_model(client) -> dict[str, str]:
    """A portfolio whose pilot was built at a cost, published, released with a playbook and accepted by a person,
    while its run goes on with the followers. The pilot holds what its fingerprint covers: processes linked to each
    other, to a library process and to a registered background, a parameter driving an exchange by formula, a tag;
    and it is fingerprinted with the LCIA method its profile computes. Returns the ids a test reaches it by."""
    maintenance_model.background()
    pid = portfolio(client, "Moving")
    run_import(client, pid, xlsx([[f"S-{n}", f"Shampoo {n}", "Kleen", "Hair care", 250, 2.99] for n in range(3)]))
    cur = _ok(client.get(f"{API}/portfolios/{pid}/profile", headers=H))
    _ok(client.post(f"{API}/portfolios/{pid}/profile",
                    json={"body": dict(cur["body"], background={"database": "bg"}, methods=[maintenance_model.METHOD],
                                       pilots_per_family=1)}, headers=H))
    ids = [p["id"] for p in products(client, pid)]
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": ids, "family": "Shampoo", "state": "confirmed"}, headers=H))
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids}, headers=H))["run"]
    pilot = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
    model, attempt = _start(client, pilot, "Moving pilot")
    # The worker's build, written as the maintenance tests write theirs; the model keeps the birth it was bound by.
    bd = get_bd()
    birth = bd.databases[model]["prism_birth"]
    maintenance_model.build(client, H, db=model)
    bd.databases[model]["prism_birth"] = birth
    bd.databases.flush()

    _ok(client.post(f"{API}/attempts/{attempt}/ledger",
                    json={"request_id": "moving-req", "leg": "main", "model": "m", "cost_usd": 0.2}, headers=H))
    _end(client, pilot, attempt, "done")
    _publish(client, pilot, attempt, _signals(0.25))
    assert _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"] is None  # waits for the release
    _ok(client.post(f"{API}/runs/{run['id']}/release",
                    json={"decisions": [{"family": "Shampoo", "playbook": "Bottle first."}]}, headers=H))
    accepted = _ok(client.post(f"{API}/portfolios/{pid}/accept",
                               json={"binding_ids": [_binding(client, pilot["id"])["id"]]}, headers=H))
    assert accepted["accepted"] == 1
    return {"portfolio": pid, "run": run["id"], "task": pilot["id"], "model": model}


def _rows(leave_out: dict[str, set[str]] | None = None) -> dict[str, list[tuple]]:
    """Every row of every table of the active workspace's orchestration file, without the columns named."""
    from prism_lca.orchestration import store

    out: dict[str, list[tuple]] = {}
    with store.reading() as conn:
        names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                            "AND name NOT LIKE 'sqlite_%'")]
        for name in names:
            cur = conn.execute(f"SELECT * FROM {name}")
            keep = [i for i, d in enumerate(cur.description) if d[0] not in (leave_out or {}).get(name, ())]
            out[name] = sorted((tuple(r[i] for i in keep) for r in cur), key=repr)
    return out


def _what_the_mode_shows(client, built: dict[str, str]) -> dict:
    """The portfolio as a person sees it in the mode: its list, products, review queue, results, the count of
    outdated models a run without AI would give back, and where its model stands."""
    pid = built["portfolio"]
    return {
        "portfolios": _ok(client.get(f"{API}/portfolios", headers=H)),
        "products": products(client, pid),
        "review": _ok(client.get(f"{API}/portfolios/{pid}/review", headers=H)),
        "results": _ok(client.get(f"{API}/portfolios/{pid}/results", headers=H)),
        "back": _ok(client.get(f"{API}/portfolios/{pid}/back-to-review", headers=H)),
        "binding": _binding(client, built["task"]),
        "model": _ok(client.get(f"{API}/model", params={"database": built["model"]}, headers=H)),
    }


def _published_unchanged(task_id: str) -> bool:
    """Whether the model, read now in the active workspace, has the fingerprint it was published with — computed
    from the model, what it draws on and the methods its profile computes."""
    from prism_lca.orchestration import bindings, store

    with store.reading() as conn:
        row = conn.execute("SELECT * FROM binding WHERE task_id = ?", (task_id,)).fetchone()
    return bindings._as_published(row)


def test_a_restored_workspace_backup_carries_the_portfolio_and_its_acceptance(client, project, tmp_path):
    built = _accepted_model(client)
    run_id, task_id, model = built["run"], built["task"], built["model"]
    rows, shown = _rows(SWEPT), _what_the_mode_shows(client, built)
    # The history a move must not lose is there to lose: the run's ledger, the release, the acceptance.
    for table in ("portfolio", "product", "run", "task", "attempt", "ledger", "binding", "pilot_release",
                  "accepted_result"):
        assert rows[table], table
    assert shown["binding"]["state"] == "accepted" and shown["model"]["model"]["state"] == "accepted"
    assert shown["back"] == {"back": 0, "stay": 0, "why": []}  # no model is outdated
    fingerprint = shown["binding"]["fingerprint"]
    assert _published_unchanged(task_id)
    run = _ok(client.get(f"{API}/runs/{run_id}", headers=H))
    assert run["state"] == "running"  # the backup is taken while the run goes on with its followers
    pilot_state = {t["id"]: t["state"] for t in run["tasks"]}[task_id]

    path = _ok(client.post("/api/v1/system/backup", json={"directory": str(tmp_path)}, headers=H))["path"]
    # The second computer: the same name is taken on this one, so the backup is restored under another.
    moved = _ok(client.post("/api/v1/projects/restore", json={"path": path, "project_name": f"{project} moved"},
                            headers=H))["project_name"]
    _ok(client.post(f"/api/v1/projects/{moved}/activate", headers=H))
    try:
        from prism_lca.orchestration import store

        assert get_bd().projects.current == moved
        assert store.data_dir().is_relative_to(get_bd().projects.dir)
        # Every row is as it was written, but for the run nothing works any more: opened, the workspace finds it
        # interrupted, as the app start would — with the pilot where it got to and the followers waiting.
        assert _rows(SWEPT) == rows
        run = _ok(client.get(f"{API}/runs/{run_id}", headers=H))
        assert (run["state"], run["pause_rule"]) == ("interrupted", "restart")
        states = {t["id"]: t["state"] for t in run["tasks"]}
        assert states.pop(task_id) == pilot_state and set(states.values()) == {"interrupted"}
        assert _what_the_mode_shows(client, built) == shown
        # The model there is the model accepted here: the fingerprint, computed from the restored model, its
        # background and library and the method, is the stored one — so nothing outdates it on the way.
        assert _binding(client, task_id)["fingerprint"] == fingerprint
        assert _published_unchanged(task_id)
        # Resume goes on with the followers; the accepted pilot is not built again.
        _ok(client.post(f"{API}/runs/{run_id}/state", json={"to": "running"}, headers=H))
        follower = _ok(client.post(f"{API}/runs/{run_id}/next", headers=H))["task"]
        assert follower is not None and follower["id"] != task_id

        # The comparison sees what the model draws on: a changed method there no longer matches the stored one…
        get_bd().Method(tuple(maintenance_model.METHOD)).write([(("biosphere", "co2"), 2.0)])
        assert not _published_unchanged(task_id)
        # …and the workspace there keeps the rule here: a change to the accepted model outdates it.
        _ok(client.post("/api/v1/params", json={"database": model, "name": "a", "amount": 3.0}, headers=H))
        assert _binding(client, task_id)["state"] == "stale"
    finally:
        _ok(client.post(f"/api/v1/projects/{project}/activate", headers=H))
    # The two are separate workspaces: what changed there leaves the model here accepted, as published.
    assert _binding(client, task_id)["state"] == "accepted"
    assert _published_unchanged(task_id)


def test_a_backup_restored_over_the_open_workspace_interrupts_its_run(client, project, tmp_path):
    """The other way a backup becomes a workspace: restored over the one that is open, with no switch to open it.
    Its run, working when the backup was taken, is interrupted there too — Resume is offered, and the acceptance
    stays."""
    built = _accepted_model(client)
    path = _ok(client.post("/api/v1/system/backup", json={"directory": str(tmp_path)}, headers=H))["path"]
    assert _ok(client.post("/api/v1/projects/restore", json={"path": path, "overwrite": True},
                           headers=H))["project_name"] == project
    assert get_bd().projects.current == project
    run = _ok(client.get(f"{API}/runs/{built['run']}", headers=H))
    assert (run["state"], run["pause_rule"]) == ("interrupted", "restart")
    assert _binding(client, built["task"])["state"] == "accepted"
    assert _published_unchanged(built["task"])
