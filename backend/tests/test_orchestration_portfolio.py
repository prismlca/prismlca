"""Classification states, profile and rule revisions, and removing the orchestration data — which must
leave every model and every other workspace file as it was."""
from __future__ import annotations

import hashlib
from pathlib import Path

from test_orchestration_import import API, ROWS, H, portfolio, products, run_import, xlsx
from test_orchestration_review import _binding, _end, _ok, _publish, _signals, _start


def test_classification_proposals_land_only_on_pending_products(client, project):
    pid = portfolio(client)
    run_import(client, pid, xlsx(ROWS))
    pending = client.get(f"{API}/portfolios/{pid}/classify/pending", headers=H).json()
    assert pending["total"] == 3 and pending["families"] == []
    items = {i["key"]: i for i in pending["items"]}
    assert items["A-1"]["size"] == "0.25 l" and items["A-1"]["category"] == "Personal care > Hair care"

    # A person decides one product first; the late model answer must not overwrite it.
    client.post(f"{API}/portfolios/{pid}/classify/decide",
                json={"product_ids": [items["A-3"]["product_id"]], "family": "Liquid soap", "state": "confirmed"},
                headers=H)
    decisions = [
        {"product_id": items["A-1"]["product_id"], "family": "Shampoo", "note": "hair wash"},
        {"product_id": items["A-2"]["product_id"], "family": "shampoo", "duplicate_of": items["A-1"]["product_id"]},
        {"product_id": items["A-3"]["product_id"], "family": "Soap bar"},
    ]
    r = client.post(f"{API}/portfolios/{pid}/classify/apply", json={"decisions": decisions}, headers=H)
    assert r.json() == {"applied": 2, "skipped": 1}
    by_key = {p["key"]: p for p in products(client, pid)}
    assert by_key["A-1"]["family"] == "Shampoo" and by_key["A-1"]["classification"] == "proposed"
    assert by_key["A-2"]["family"] == "Shampoo"  # the existing spelling wins
    assert by_key["A-2"]["near_duplicate_of"] == by_key["A-1"]["id"]
    assert by_key["A-3"]["family"] == "Liquid soap" and by_key["A-3"]["classification"] == "confirmed"

    # The family is a leaf below the category.
    nodes = {n["id"]: n for n in client.get(f"{API}/portfolios/{pid}/tree", headers=H).json()["nodes"]}
    shampoo = nodes[by_key["A-1"]["node_id"]]
    assert shampoo["name"] == "Shampoo" and shampoo["family_key"] == "Shampoo"
    assert nodes[shampoo["parent_id"]]["name"] == "Hair care"

    r = client.post(f"{API}/portfolios/{pid}/classify/confirm", json={"product_ids": None}, headers=H)
    assert r.json() == {"confirmed": 2}
    fams = client.get(f"{API}/portfolios/{pid}/families", headers=H).json()["families"]
    assert fams == [{"name": "Shampoo", "products": 2}, {"name": "Liquid soap", "products": 1}]


def test_the_run_gets_every_family_with_the_categories_of_its_products(client, project):
    """A batch is shown the families of its own categories first, and a family left out would be named again."""
    pid = portfolio(client)
    n = 320
    rows = [[f"F-{i}", f"Product {i}", *ROWS[1][2:]] for i in range(n)] + [ROWS[2]]
    run_import(client, pid, xlsx(rows))
    items = client.get(f"{API}/portfolios/{pid}/classify/pending", headers=H).json()["items"]
    decisions = [{"product_id": i["product_id"], "family": f"Family {i['key']}"}
                 for i in items if i["key"].startswith("F-")]
    _ok(client.post(f"{API}/portfolios/{pid}/classify/apply", json={"decisions": decisions}, headers=H))
    pending = client.get(f"{API}/portfolios/{pid}/classify/pending", headers=H).json()
    assert len(pending["items"]) == 1 and len(pending["families"]) == n
    category = next(i["category"] for i in items if i["key"] == "F-0")
    assert category and all(f["categories"] == [category] for f in pending["families"])


def test_unclassifiable_and_back_to_pending(client, project):
    pid = portfolio(client)
    run_import(client, pid, xlsx(ROWS))
    first = client.get(f"{API}/portfolios/{pid}/classify/pending", headers=H).json()["items"][0]
    client.post(f"{API}/portfolios/{pid}/classify/apply",
                json={"decisions": [{"product_id": first["product_id"], "family": None, "note": "no data"}]},
                headers=H)
    p = [x for x in products(client, pid) if x["id"] == first["product_id"]][0]
    assert p["classification"] == "unclassifiable" and p["classification_note"] == "no data"
    client.post(f"{API}/portfolios/{pid}/classify/decide",
                json={"product_ids": [first["product_id"]], "state": "pending"}, headers=H)
    pending = client.get(f"{API}/portfolios/{pid}/classify/pending", headers=H).json()
    assert pending["total"] == 3


def test_profile_revisions_are_immutable_and_validated(client, project):
    pid = portfolio(client)
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    assert cur["rev"] == 0 and cur["body"]["concurrency"] == 4
    body = dict(cur["body"], purpose="Screening footprints", future_key={"kept": True})
    body["background"] = {"database": ""}
    r = client.post(f"{API}/portfolios/{pid}/profile", json={"body": body}, headers=H)
    assert r.json() == {"rev": 1, "created": True, "outdated": 0}
    # Same body again: no new revision.
    assert client.post(f"{API}/portfolios/{pid}/profile", json={"body": body}, headers=H).json()["created"] is False
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    assert cur["body"]["future_key"] == {"kept": True}
    bad = dict(body, concurrency=12)
    r = client.post(f"{API}/portfolios/{pid}/profile", json={"body": bad}, headers=H)
    assert r.status_code == 400 and "Products at a time" in r.json()["error"]["message"]
    bad = dict(body, background={"database": "not-here"})
    assert client.post(f"{API}/portfolios/{pid}/profile", json={"body": bad}, headers=H).status_code == 400


def test_rules_freeze_the_skill_text(client, project):
    pid = portfolio(client)
    skill = client.post("/api/v1/ai/skills", json={"name": "House rules", "content": "Use PP for caps."},
                        headers=H).json()
    r = client.post(f"{API}/portfolios/{pid}/rules",
                    json={"skills": [skill["id"]], "rules": [{"text": "Electricity: DE mix"}, "  "]}, headers=H)
    assert r.json() == {"rev": 1, "created": True, "outdated": 0}
    cur = client.get(f"{API}/portfolios/{pid}/rules", headers=H).json()
    assert cur["skills"][0]["state"] == "same"
    assert cur["rules"] == [{"id": "R1", "text": "Electricity: DE mix"}]
    client.post(f"/api/v1/ai/skills/{skill['id']}", json={"content": "Use HDPE for caps."}, headers=H)
    assert client.get(f"{API}/portfolios/{pid}/rules", headers=H).json()["skills"][0]["state"] == "changed"
    # Another edit on the page keeps the frozen text; only an explicit refresh takes the new one.
    rules = [{"id": "R1", "text": "Electricity: DE mix"}, {"text": "Transport: 300 km"}]
    client.post(f"{API}/portfolios/{pid}/rules", json={"skills": [skill["id"]], "rules": rules}, headers=H)
    assert client.get(f"{API}/portfolios/{pid}/rules", headers=H).json()["skills"][0]["state"] == "changed"
    client.post(f"{API}/portfolios/{pid}/rules",
                json={"skills": [skill["id"]], "rules": rules, "refresh": True}, headers=H)
    assert client.get(f"{API}/portfolios/{pid}/rules", headers=H).json()["skills"][0]["state"] == "same"
    # A skill deleted in Settings stays frozen in the rules, and the page can still be edited.
    client.post(f"/api/v1/ai/skills/{skill['id']}/delete", headers=H)
    r = client.post(f"{API}/portfolios/{pid}/rules",
                    json={"skills": [skill["id"]], "rules": rules[:1]}, headers=H)
    assert r.status_code == 200, r.text
    cur = client.get(f"{API}/portfolios/{pid}/rules", headers=H).json()
    assert cur["skills"][0]["state"] == "gone" and cur["skills"][0]["name"] == "House rules"
    # A rule keeps its id when another goes.
    client.post(f"{API}/portfolios/{pid}/rules",
                json={"skills": [], "rules": [{"id": "R1", "text": "a"}, {"text": "b"}]}, headers=H)
    client.post(f"{API}/portfolios/{pid}/rules", json={"skills": [], "rules": [{"id": "R2", "text": "b"},
                                                                                {"text": "c"}]}, headers=H)
    assert client.get(f"{API}/portfolios/{pid}/rules", headers=H).json()["rules"] == [
        {"id": "R2", "text": "b"}, {"id": "R3", "text": "c"}]
    assert client.post(f"{API}/portfolios/{pid}/rules", json={"skills": ["nope"]}, headers=H).status_code == 404


def _workspace_files(root: Path) -> dict[str, str]:
    return {
        str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
        for p in sorted(root.rglob("*"))
        if p.is_file() and "orchestration" not in p.relative_to(root).parts
    }


def test_remove_orchestration_data_touches_nothing_else(client, project):
    from prism_lca.engine.bootstrap import get_bd

    r = client.post("/api/v1/databases/foreground", json={"name": "Model A"}, headers=H)
    assert r.status_code == 200, r.text
    client.post("/api/v1/ai/skills", json={"name": "Keep me", "content": "x"}, headers=H)
    pid = portfolio(client)
    run_import(client, pid, xlsx(ROWS))
    root = Path(get_bd().projects.dir)
    meta = root / "prism_meta" / "orchestration"
    assert (meta / "orchestration.db").exists() and any((meta / "sources").iterdir())
    before = _workspace_files(root)
    databases_before = sorted(get_bd().databases)

    assert client.post(f"{API}/data/remove", headers=H).json() == {"removed": True}
    assert not meta.exists()
    assert _workspace_files(root) == before
    assert sorted(get_bd().databases) == databases_before
    assert client.get(f"{API}/portfolios", headers=H).json() == {"exists": False, "portfolios": []}
    # Reading did not bring the folder back.
    assert not meta.exists()
    assert client.post(f"{API}/data/remove", headers=H).json() == {"removed": False}


def test_delete_portfolio_keeps_the_others(client, project):
    from prism_lca.orchestration import store

    keep, drop = portfolio(client, "Keep"), portfolio(client, "Drop")
    kept_file, dropped_file = xlsx(ROWS), xlsx(ROWS[:1])
    run_import(client, keep, kept_file)
    run_import(client, drop, dropped_file, name="other.xlsx")
    assert client.post(f"{API}/portfolios/{drop}/delete", headers=H).json() == {"deleted": True}
    names = [p["name"] for p in client.get(f"{API}/portfolios", headers=H).json()["portfolios"]]
    assert names == ["Keep"]
    assert len(products(client, keep)) == 3
    assert client.get(f"{API}/portfolios/{drop}/products", headers=H).status_code == 404
    # The deleted portfolio's original goes, the other's stays.
    originals = {p.stem for p in (store.data_dir() / "sources").iterdir() if p.is_file()}
    assert hashlib.sha256(kept_file).hexdigest() in originals
    assert hashlib.sha256(dropped_file).hexdigest() not in originals


def _with_history(client, name: str) -> str:
    """A portfolio whose pilot was built at a cost, released with a playbook, and accepted by a person."""
    pid = portfolio(client, name)
    run_import(client, pid, xlsx([[f"S-{n}", f"Shampoo {n}", "Kleen", "Hair care", 250, 2.99] for n in range(3)]))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile",
                    json={"body": dict(cur["body"], background={"database": ""}, pilots_per_family=1)}, headers=H))
    ids = [p["id"] for p in products(client, pid)]
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": ids, "family": "Shampoo", "state": "confirmed"}, headers=H))
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids}, headers=H))["run"]
    pilot = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
    _, attempt = _start(client, pilot, f"{name} pilot")
    _ok(client.post(f"{API}/attempts/{attempt}/ledger",
                    json={"request_id": f"{name}-req", "leg": "main", "model": "m", "cost_usd": 0.2}, headers=H))
    _end(client, pilot, attempt, "done")
    _publish(client, pilot, attempt, _signals(0.25))
    assert _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"] is None  # waits for the release
    _ok(client.post(f"{API}/runs/{run['id']}/release",
                    json={"decisions": [{"family": "Shampoo", "playbook": "Bottle first."}]}, headers=H))
    accepted = _ok(client.post(f"{API}/portfolios/{pid}/accept",
                               json={"binding_ids": [_binding(client, pilot["id"])["id"]]}, headers=H))
    assert accepted["accepted"] == 1
    return pid


def test_delete_portfolio_with_runs_costs_and_accepted_models(client, project):
    """Its ledger, accepted results and pilot releases go with it; every other row stays as it was, the index of
    the models it built among them (the models are the workspace's)."""
    from prism_lca.orchestration import store

    keep, drop = _with_history(client, "Keep"), _with_history(client, "Drop")

    def tables() -> dict[str, list[tuple]]:
        with store.reading() as conn:
            names = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                                "AND name NOT LIKE 'sqlite_%'")]
            return {n: sorted((tuple(r) for r in conn.execute(f"SELECT * FROM {n}")), key=repr) for n in names}

    # The ids a row of the dropped portfolio names, one of them at least: its own, its runs', tasks', attempts',
    # products', sources', models' (bindings) and knowledge entries'.
    with store.reading() as conn:
        def ids(sql: str) -> set[str]:
            return {r[0] for r in conn.execute(sql, (drop,))}

        runs_ = "SELECT id FROM run WHERE portfolio_id = ?"
        products_ = "SELECT id FROM product WHERE portfolio_id = ?"
        marks = {drop} | ids(runs_) | ids(products_) | ids("SELECT id FROM source WHERE portfolio_id = ?") \
            | ids(f"SELECT id FROM task WHERE run_id IN ({runs_})") \
            | ids(f"SELECT id FROM attempt WHERE task_id IN (SELECT id FROM task WHERE run_id IN ({runs_}))") \
            | ids(f"SELECT id FROM binding WHERE product_id IN ({products_})") \
            | ids("SELECT id FROM knowledge WHERE portfolio_id = ?")

    def mentions(row: tuple) -> bool:
        return any(isinstance(v, str) and (v in marks or any(len(m) == 36 and m in v for m in marks)) for v in row)

    before = tables()
    for table in ("ledger", "accepted_result", "pilot_release", "attempt", "knowledge"):
        assert {mentions(r) for r in before[table]} == {True, False}, table  # rows of both portfolios
    assert client.post(f"{API}/portfolios/{drop}/delete", headers=H).json() == {"deleted": True}
    after = tables()
    assert {t: rows for t, rows in after.items() if any(mentions(r) for r in rows)} == {}
    assert after == {t: [r for r in rows if not mentions(r)] for t, rows in before.items()}
    assert {r[0] for r in after["idx_result"]} == {"Keep pilot", "Drop pilot"}
    assert [p["name"] for p in client.get(f"{API}/portfolios", headers=H).json()["portfolios"]] == ["Keep"]
    assert len(products(client, keep)) == 3


def test_a_portfolio_notes_its_folder_of_the_model_list(client, project):
    """A run files a portfolio's models in one folder of the model list. The orchestration tells it what to
    name a new folder after and which models were built before, and notes which folder it is; the folder is
    the core's, so it stays with its models when the portfolio's data goes."""
    keep, other = _with_history(client, "Keep"), _with_history(client, "Other")
    url = f"{API}/portfolios/{keep}/folder"
    assert _ok(client.get(url, headers=H)) == {"name": "Keep", "folder_id": None, "models": ["Keep pilot"]}

    folder = _ok(client.post("/api/v1/databases/folders", json={"name": "Keep"}, headers=H))
    assert _ok(client.post(url, json={"folder_id": folder["id"]}, headers=H)) == {"folder_id": folder["id"]}
    _ok(client.post("/api/v1/databases/folders/assign", json={"database": "Keep pilot", "folder_id": folder["id"]},
                    headers=H))
    assert _ok(client.get(url, headers=H))["folder_id"] == folder["id"]
    assert _ok(client.get(f"{API}/portfolios/{other}/folder", headers=H)) == {
        "name": "Other", "folder_id": None, "models": ["Other pilot"]}

    # A worker learns the portfolio with its briefing: that is how it finds the folder.
    run = _ok(client.get(f"{API}/portfolios/{keep}/runs", headers=H))["runs"][0]
    task = _ok(client.get(f"{API}/runs/{run['id']}", headers=H))["tasks"][0]
    assert _ok(client.get(f"{API}/tasks/{task['id']}/briefing", headers=H))["run"]["portfolio_id"] == keep

    # A model that is gone is not offered for filing, whatever its binding still says.
    from prism_lca.orchestration import store

    with store.writing() as conn:
        conn.execute("UPDATE binding SET database = 'Gone since' WHERE database = 'Other pilot'")
    assert _ok(client.get(f"{API}/portfolios/{other}/folder", headers=H))["models"] == []

    assert client.post(f"{API}/portfolios/{keep}/delete", headers=H).json() == {"deleted": True}
    assert client.get(url, headers=H).status_code == 404
    assert client.post(url, json={"folder_id": folder["id"]}, headers=H).status_code == 404
    state = _ok(client.get("/api/v1/databases/folders", headers=H))
    assert state["folders"] == [folder] and state["of"] == {"Keep pilot": folder["id"]}


def test_a_backup_waits_for_orchestration_writes(client, project):
    """The archive is taken with no connection open on the orchestration file, so it never catches the
    file in the middle of a write; a write that arrives meanwhile waits for the archive."""
    import threading

    from prism_lca.engine import project_backup
    from prism_lca.orchestration import portfolios, store

    portfolio(client, "First")
    done = threading.Event()
    with project_backup.writers_held():
        writer = threading.Thread(target=lambda: (portfolios.create("Second"), done.set()))
        writer.start()
        assert not done.wait(0.3)
        assert not (store.data_dir() / f"{store.DB_NAME}-wal").exists()
    writer.join(5)
    assert done.is_set()


def test_portfolio_names_are_unique(client, project):
    portfolio(client, "Same")
    r = client.post(f"{API}/portfolios", json={"name": "same"}, headers=H)
    assert r.status_code == 409


def test_newer_file_is_refused(client, project):
    import sqlite3

    from prism_lca.orchestration import schema, store

    portfolio(client)
    conn = sqlite3.connect(store.data_dir() / store.DB_NAME)
    conn.execute(f"PRAGMA user_version = {schema.VERSION + 1}")
    conn.close()
    r = client.get(f"{API}/portfolios", headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "orchestration_newer"
