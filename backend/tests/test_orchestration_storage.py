"""What the orchestration mode keeps on disk and frees (orchestration/storage.py, backups.py, importer.py): backups are
written compressed and old plain ones still read; a backup's file stays while it is its model's newest or younger
than 30 days, and never while its run or task has not ended or a planned restore refers to it; a freed backup keeps
its row and answers a restore with ``backup_expired``; each source keeps the originals of its newest three
snapshots; abandoned uploads go after a day; the summary and the free route say the same numbers."""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import time
import uuid
from datetime import UTC, datetime, timedelta

import pytest
from test_orchestration_import import API, ROWS, H, portfolio, run_import, upload, xlsx
from test_orchestration_work_orders import _carry_out, _ok, _order, _setup, _targets

from prism_lca.engine import reservation
from prism_lca.errors import PrismError
from prism_lca.orchestration import backups, importer, storage, store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _ago(days: float) -> str:
    return (datetime.now(UTC) - timedelta(days=days)).isoformat()


def _world(client) -> dict:
    """A portfolio with products and a profile: what runs and tasks refer to."""
    pid = portfolio(client)
    run_import(client, pid, xlsx(ROWS))
    with store.writing() as conn:
        product = dict(conn.execute("SELECT id, current_revision_id FROM product WHERE portfolio_id = ? LIMIT 1",
                                    (pid,)).fetchone())
        conn.execute("INSERT INTO profile_revision (id, portfolio_id, rev, body, created_at, created_by) "
                     "VALUES ('prof', ?, 1, '{}', ?, 'test')", (pid, _ago(0)))
    return {"portfolio": pid, **product}


def _backup(world: dict, name: str, *, birth: str, days: float, run: str = "done", task: str = "finished") -> str:
    """A backup row of its own run and task, and its file."""
    backup_id = f"bk-{uuid.uuid4()}"
    at = _ago(days)
    with store.writing() as conn:
        conn.execute("INSERT INTO run (id, portfolio_id, title, state, profile_revision_id, settings, kind, created_at, "
                     "updated_at) VALUES (?, ?, ?, ?, 'prof', '{}', 'maintenance', ?, ?)",
                     (f"run-{name}", world["portfolio"], name, run, at, at))
        conn.execute("INSERT INTO task (id, run_id, product_id, product_revision_id, sort, state, strategy, updated_at) "
                     "VALUES (?, ?, ?, ?, 0, ?, 'apply_plan', ?)",
                     (f"task-{name}", f"run-{name}", world["id"], world["current_revision_id"], task, at))
        conn.execute("INSERT INTO backup (id, kind, task_id, binding_id, model, birth, content, sha256, binding, results, "
                     "assumptions, knowledge, created_at, bytes) VALUES (?, 'before_task', ?, 'b', ?, ?, 'c', 'x', '{}', "
                     "'[]', '[]', '[]', ?, 1000)", (backup_id, f"task-{name}", birth, birth, at))
    path = backups.paths(backup_id)[0]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * 1000)
    return backup_id


def _freed(backup_id: str) -> bool:
    with store.reading() as conn:
        row = conn.execute("SELECT freed_at FROM backup WHERE id = ?", (backup_id,)).fetchone()
    assert row is not None  # freeing keeps the row
    gone = not any(p.exists() for p in backups.paths(backup_id))
    assert gone == bool(row["freed_at"]), backup_id
    return gone


def test_a_backup_stays_while_it_is_its_models_newest_or_young_or_its_run_has_not_ended(client, project):
    world = _world(client)
    old = _backup(world, "old", birth="m1", days=40)
    just_over = _backup(world, "just-over", birth="m1", days=30 + 1 / 24)
    just_under = _backup(world, "just-under", birth="m1", days=30 - 1 / 24)
    _backup(world, "m1-newest", birth="m1", days=1)
    alone = _backup(world, "alone", birth="m2", days=100)  # the newest of its model, however old
    running = _backup(world, "running", birth="m3", days=60, run="running")
    paused = _backup(world, "paused", birth="m3", days=59, run="interrupted")
    waiting = _backup(world, "waiting", birth="m3", days=58, task="waiting_for_decision")
    planned = _backup(world, "planned", birth="m3", days=57)
    _backup(world, "m3-newest", birth="m3", days=1)
    with store.writing() as conn:
        conn.execute("INSERT INTO operation (id, task_id, kind, target, state, payload, created_at, updated_at) VALUES "
                     "('op-restore', 'task-planned', 'restore', '{}', 'planned', ?, ?, ?)",
                     (json.dumps({"backup": planned, "request": "r"}), _ago(0), _ago(0)))

    out = _ok(client.post(f"{API}/storage/free", headers=H))

    assert out["backups"] == 2 and out["bytes"] == 2000
    assert _freed(old) and _freed(just_over)
    assert not any(_freed(b) for b in (just_under, alone, running, paused, waiting, planned))
    # Nothing left to free: a second call finds nothing.
    assert _ok(client.post(f"{API}/storage/free", headers=H))["backups"] == 0


def test_the_automatic_free_is_bounded_and_takes_the_oldest_first(client, project):
    world = _world(client)
    ids = [_backup(world, f"b{n}", birth="m1", days=90 - n) for n in range(4)]
    assert storage.free(limit=2)["backups"] == 2
    assert [_freed(b) for b in ids] == [True, True, False, False]


def test_a_backup_is_written_compressed_and_one_written_plain_still_reads(client, token, project):
    pid, _ids = _setup(client, token)
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("Green power")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    _carry_out(client, token, started["run_id"], run_h)
    reservation.release(held["token"])
    backup = backups.get(_targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))
                         ["Shampoo Mild"]["backup"]["id"])
    packed, plain = backups.paths(backup["id"])
    assert packed.exists() and not plain.exists()
    assert backup["bytes"] == packed.stat().st_size
    data = gzip.decompress(packed.read_bytes())
    assert len(data) > 2 * backup["bytes"]  # JSON compresses well; that is the point
    assert hashlib.sha256(data).hexdigest() == backup["sha256"]  # over the JSON, not the compressed bytes
    point = backups.point(backup)

    # A backup from before compression: the same JSON in a plain file, under the same checksum.
    plain.write_bytes(data)
    packed.unlink()
    assert backups.point(backup) == point
    plan = _ok(client.post(f"{API}/backups/{backup['id']}/restore-plan", json={"request_id": "req-12345678"},
                           headers=H))
    assert plan["point"] == point
    plain.write_bytes(data + b" ")
    with pytest.raises(PrismError) as caught:
        backups.point(backup)
    assert caught.value.code == "backup_corrupt"

    # A compressed file that was damaged is refused too.
    plain.unlink()
    packed.write_bytes(gzip.compress(data)[:-12] + b"\0" * 12)
    with pytest.raises(PrismError) as caught:
        backups.point(backup)
    assert caught.value.code == "backup_corrupt"


def test_a_work_order_start_frees_expired_backups_and_a_restore_of_one_says_so(client, token, project):
    pid, _ids = _setup(client, token)
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("Green power")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    _carry_out(client, token, started["run_id"], run_h)
    reservation.release(held["token"])
    backup = backups.get(_targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))
                         ["Shampoo Mild"]["backup"]["id"])
    # Forty days later, and the model has a newer backup since.
    with store.writing() as conn:
        assert conn.execute("SELECT state FROM run WHERE id = ?", (started["run_id"],)).fetchone()[0] == "done"
        conn.execute("UPDATE backup SET created_at = ? WHERE id = ?", (_ago(40), backup["id"]))
        conn.execute("INSERT INTO backup (id, kind, task_id, binding_id, model, birth, content, sha256, binding, "
                     "results, assumptions, knowledge, created_at) SELECT 'bk-newer', 'before_restore', task_id, "
                     "binding_id, model, birth, content, sha256, binding, results, assumptions, knowledge, ? "
                     "FROM backup WHERE id = ?", (_ago(0), backup["id"]))

    second = _order(client, pid, selection='product.name = "Shampoo Kids"')
    _ok(client.post(f"{API}/work-orders/{second['id']}/dry-run", headers=H))
    _ok(client.post(f"{API}/work-orders/{second['id']}/start", json={"settings": {}}, headers=H))

    assert _freed(backup["id"])
    target = _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))["Shampoo Mild"]
    assert target["backup"]["freed_at"]
    with store.reading() as conn:
        before = conn.execute("SELECT COUNT(*) FROM backup").fetchone()[0]
    r = client.post(f"{API}/backups/{backup['id']}/restore-plan", json={"request_id": "req-12345678"}, headers=H)
    assert r.status_code == 410 and r.json()["error"]["code"] == "backup_expired", r.text
    assert "removed to save space" in r.json()["error"]["message"]
    with store.reading() as conn:  # no backup taken for a restore that cannot happen
        assert conn.execute("SELECT COUNT(*) FROM backup").fetchone()[0] == before
    with pytest.raises(PrismError) as caught:
        backups.point(backups.get(backup["id"]))
    assert caught.value.code == "backup_expired"


def _rows(n: int) -> list[list]:
    return [[f"A-{i}", f"Product {i}", "Brand", "Cat > Sub", 100 + n, 1.5] for i in range(3)]


def test_each_source_keeps_the_originals_of_its_newest_three_snapshots_and_its_history(client, project):
    pid = portfolio(client)
    files = [xlsx(_rows(n)) for n in range(5)]
    _, first = run_import(client, pid, files[0])
    source = first["source_id"]
    for content in files[1:]:
        run_import(client, pid, content, source_id=source)
    # Another portfolio's newest import is the same file as this source's oldest: it stays for that one.
    other = portfolio(client, "Other")
    run_import(client, other, files[0])
    sha = [hashlib.sha256(f).hexdigest() for f in files]
    folder = importer.sources_dir()
    on_disk = {p.stem for p in folder.iterdir() if p.is_file()}
    assert set(sha) <= on_disk

    out = _ok(client.post(f"{API}/storage/free", headers=H))

    assert out["originals"] == 1
    on_disk = {p.stem for p in folder.iterdir() if p.is_file()}
    assert on_disk == {sha[0], sha[2], sha[3], sha[4]}
    assert not (folder / f"{sha[1]}.json").exists()  # the name beside it goes with it
    with store.reading() as conn:  # the rows stay
        assert conn.execute("SELECT COUNT(*) FROM source_snapshot WHERE source_id = ?", (source,)).fetchone()[0] == 5
    # The history reads the revisions in the database, not the originals.
    product = _ok(client.get(f"{API}/portfolios/{pid}/products", headers=H))["products"][0]
    history = _ok(client.get(f"{API}/portfolios/{pid}/products/{product['id']}", headers=H))
    assert history["revisions"] == 5
    assert all(h["changes"] for h in history["history"][:-1])  # newest first; the first import changed nothing


def test_abandoned_uploads_go_after_a_day(client, project):
    pid = portfolio(client)
    old = upload(client, pid, xlsx(ROWS[:1]))
    fresh = upload(client, pid, xlsx(ROWS[:2]))
    pending = importer.sources_dir() / "pending"
    day_ago = time.time() - importer.PENDING_TTL_S - 60
    for path in pending.glob(f"{old}.*"):
        os.utime(path, (day_ago, day_ago))
    assert {p.name for p in importer.stale_uploads()} == {f"{old}.xlsx", f"{old}.json"}

    out = _ok(client.post(f"{API}/storage/free", headers=H))

    assert out["pending"] == 1
    assert sorted(p.name for p in pending.iterdir()) == [f"{fresh}.json", f"{fresh}.xlsx"]


def test_an_upload_chosen_again_starts_its_day_anew(client, project):
    pid = portfolio(client)
    content = xlsx(ROWS[:1])
    uid = upload(client, pid, content)
    path = importer.sources_dir() / "pending" / f"{uid}.xlsx"
    day_ago = time.time() - importer.PENDING_TTL_S + 60
    os.utime(path, (day_ago, day_ago))
    assert upload(client, pid, content) == uid
    assert path.stat().st_mtime > time.time() - 60


def test_the_summary_says_what_is_on_disk_and_what_free_would_release(client, project):
    assert _ok(client.get(f"{API}/storage", headers=H))["exists"] is False
    assert not store.data_dir().exists()  # reading leaves no trace
    world = _world(client)
    _backup(world, "old", birth="m1", days=40)
    _backup(world, "new", birth="m1", days=1)
    # Leftovers: a file without a row from a write that stopped long ago, and a fresh one whose row is coming.
    stray = backups.paths(f"bk-{uuid.uuid4()}")[0]
    stray.write_bytes(b"y" * 10)
    os.utime(stray, (time.time() - 2 * storage.STRAY_AGE_S,) * 2)
    coming = backups.paths(f"bk-{uuid.uuid4()}")[0]
    coming.write_bytes(b"z" * 10)

    summary = _ok(client.get(f"{API}/storage", headers=H))

    assert summary["exists"] is True
    assert summary["database"]["bytes"] > 0
    assert summary["backups"] == {"bytes": 2020, "count": 2, "freed": 0}
    assert summary["sources"]["count"] == 1 and summary["sources"]["bytes"] > 0
    assert summary["pending"] == {"bytes": 0, "count": 0}
    assert summary["free"] == {"bytes": 1010, "backups": 1, "originals": 0, "pending": 0, "leftovers": 1}
    assert summary["total_bytes"] == (summary["database"]["bytes"] + 2020 + summary["sources"]["bytes"])
    assert summary["rules"] == {"backup_days": 30, "originals_per_source": 3, "pending_hours": 24}

    assert _ok(client.post(f"{API}/storage/free", headers=H)) == summary["free"]
    assert not stray.exists() and coming.exists()
    after = _ok(client.get(f"{API}/storage", headers=H))
    assert after["backups"] == {"bytes": 1010, "count": 1, "freed": 1}
    assert after["free"]["bytes"] == 0


def test_freeing_a_workspace_without_orchestration_data_creates_nothing(client, project):
    assert _ok(client.post(f"{API}/storage/free", headers=H)) == {"bytes": 0, "backups": 0, "originals": 0,
                                                                     "pending": 0, "leftovers": 0}
    assert not store.data_dir().exists()
