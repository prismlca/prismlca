"""Product photos (orchestration/photos.py): the address a list delivers stays out of the product data and of every
model's hash, only a whole JPEG of the agreed size is kept, and a saved photo outlives a new address."""
from __future__ import annotations

import base64
import hashlib

import pytest

from prism_lca.orchestration import photos, store
from tests.test_orchestration_import import API, H

SRC = {"source_sha256": "a" * 64, "source_type": "image/webp"}


def _seg(marker: int, body: bytes) -> bytes:
    return bytes([0xFF, marker]) + (len(body) + 2).to_bytes(2) + body


def jpeg(width: int = 40, height: int = 30, pixels: bytes = b"\x12\xff\x00\x34\xff\xd0\x56") -> bytes:
    frame = b"\x08" + height.to_bytes(2) + width.to_bytes(2) + b"\x01\x01\x11\x00"
    return b"\xff\xd8" + _seg(0xE0, b"JFIF\0") + _seg(0xC0, frame) + _seg(0xDA, b"\x01\x01\x00\x00\x3f\x00") + pixels \
        + b"\xff\xd9"


def _csv(*rows: str) -> bytes:
    return ("No,Name,Photo\n" + "\n".join(rows) + "\n").encode()


MAPPING = {"columns": {"No": {"field": "article_no"}, "Name": {"field": "name"}, "Photo": {"field": "photo_url"}},
           "key": ["article_no"]}


def _ok(r):
    assert r.status_code < 400, r.text
    return r.json()


def _import(client, pid, content, mapping=MAPPING, source=None):
    up = _ok(client.post(f"{API}/portfolios/{pid}/uploads", json={"file": "l.csv", "data_b64": base64.b64encode(content).decode()}, headers=H))
    body = {"upload_id": up["upload_id"], "source_id": source, "mapping": mapping}
    preview = _ok(client.post(f"{API}/portfolios/{pid}/preview", json=body, headers=H))
    return preview, _ok(client.post(f"{API}/portfolios/{pid}/import", json=body, headers=H))


@pytest.fixture
def shop(client, project):
    pid = _ok(client.post(f"{API}/portfolios", json={"name": "Range"}, headers=H))["id"]
    _, done = _import(client, pid, _csv("1,Soap,https://cdn.example.com/v1/soap", "2,Foam,http://cdn.example.com/foam",
                                        "3,Bare,"))
    return pid, done["source_id"]


def _overview(client, pid):
    return _ok(client.get(f"{API}/portfolios/{pid}/photos", headers=H))


def _put(client, photo_id, data, **origin):
    return client.put(f"{API}/photos/{photo_id}", json={"data_b64": base64.b64encode(data).decode(), **SRC, **origin}, headers=H)


def _soap(client, pid):
    rows = _ok(client.get(f"{API}/portfolios/{pid}/products", headers=H))["products"]
    pid_ = next(r["id"] for r in rows if r["name"] == "Soap")
    return _ok(client.get(f"{API}/portfolios/{pid}/products/{pid_}", headers=H))


def test_the_address_is_no_product_data_and_only_https_waits(client, shop):
    pid, _ = shop
    o = _overview(client, pid)
    assert [w["url"] for w in o["waiting"]] == ["https://cdn.example.com/v1/soap"]
    assert o["hosts"] == [{"host": "cdn.example.com", "photos": 1}] and o["refused"] == 1
    soap = _soap(client, pid)
    assert "cdn.example.com" not in str([soap["fields"], soap["raw"], soap["provenance"]])


def test_a_new_address_changes_no_product_and_leaves_the_saved_photo_until_the_next(client, shop):
    pid, source = shop
    data = jpeg()
    assert _put(client, _overview(client, pid)["waiting"][0]["id"], data).status_code == 200
    preview, _ = _import(client, pid, _csv("1,Soap,https://cdn.example.com/v2/soap", "2,Foam,", "3,Bare,"), source=source)
    assert preview["stats"]["changed"] == 0 and preview["stats"]["photos"] == 1
    soap = _soap(client, pid)
    assert soap["photo"]["state"] == "waiting" and soap["photo"]["saved"]["current"] is False
    got = _ok(client.get(f"{API}/products/{soap['id']}/photo", headers=H))
    assert base64.b64decode(got["data_b64"]) == data and got["url"].endswith("/v1/soap")
    # The first address again: its photo is there already, nothing to fetch.
    _import(client, pid, _csv("1,Soap,https://cdn.example.com/v1/soap", "2,Foam,", "3,Bare,"), source=source)
    assert _overview(client, pid)["saved"] == 1 and _overview(client, pid)["waiting"] == []


def test_a_column_that_was_an_extra_field_marks_no_product_changed(client, project):
    pid = _ok(client.post(f"{API}/portfolios", json={"name": "Later"}, headers=H))["id"]
    rows = _csv("1,Soap,https://cdn.example.com/a")
    as_extra = {**MAPPING, "columns": {**MAPPING["columns"], "Photo": {"field": "extra"}}}
    _, done = _import(client, pid, rows, as_extra)
    for _ in range(2):
        preview, _ = _import(client, pid, rows, source=done["source_id"])
        assert preview["stats"]["changed"] == 0
    assert len(_overview(client, pid)["waiting"]) == 1
    # Out of the stored data as well: a worker reads that, and would take the address for a property of the product.
    with store.reading() as conn:
        assert not [r for r in conn.execute("SELECT normalized FROM product_revision") if "cdn.example.com" in r[0]]


@pytest.mark.parametrize("data", [
    b"<svg/>", b"\x89PNG\r\n\x1a\n" + b"\0" * 40, jpeg() + b"PK\x03\x04", jpeg()[:-2], jpeg(2000, 10), jpeg(0, 10),
    jpeg(pixels=b"\x12" + _seg(0xC0, b"\x08" + bytes([0, 9, 0, 9]) + b"\x01\x01\x11\x00")),
], ids=["svg", "png", "trailing bytes", "cut off", "too wide", "no width", "two frames"])
def test_anything_but_a_whole_jpeg_of_the_agreed_size_is_refused(client, shop, data):
    pid, _ = shop
    photo = _overview(client, pid)["waiting"][0]["id"]
    assert _put(client, photo, data).json()["error"]["code"] == "photo_invalid"
    assert not photos.folder().exists()


def test_a_failure_is_kept_and_can_be_tried_again(client, shop):
    pid, _ = shop
    photo = _overview(client, pid)["waiting"][0]["id"]
    _ok(client.post(f"{API}/photos/{photo}/failed", json={"reason": "The server answered 404."}, headers=H))
    o = _overview(client, pid)
    assert o["failures"] == [{"key": "1", "reason": "The server answered 404."}] and o["waiting"][0]["id"] == photo
    _ok(_put(client, photo, jpeg()))
    # Saved is saved: neither a late failure nor another picture replaces it.
    _ok(client.post(f"{API}/photos/{photo}/failed", json={"reason": "late"}, headers=H))
    _ok(_put(client, photo, jpeg(20, 20)))
    assert _overview(client, pid)["saved"] == 1 and len(list(photos.folder().iterdir())) == 1


def test_a_file_changed_on_disk_is_not_handed_out(client, shop):
    pid, _ = shop
    _ok(_put(client, _overview(client, pid)["waiting"][0]["id"], jpeg()))
    (photos.folder() / f"{hashlib.sha256(jpeg()).hexdigest()}.jpg").write_bytes(jpeg(10, 10))
    assert client.get(f"{API}/products/{_soap(client, pid)['id']}/photo", headers=H).status_code == 404


def test_a_column_made_private_takes_its_photos_with_it(client, shop):
    pid, source = shop
    _ok(_put(client, _overview(client, pid)["waiting"][0]["id"], jpeg()))
    private = {**MAPPING, "columns": {**MAPPING["columns"], "Photo": {"field": "private"}}}
    _import(client, pid, _csv("1,Soap,https://cdn.example.com/v1/soap"), private, source)
    assert _soap(client, pid)["photo"] is None and list(photos.folder().iterdir()) == []


@pytest.mark.parametrize("gone_between", [False, True], ids=["next delivery", "after one without the column"])
def test_a_photo_made_private_is_not_sent_from_an_old_chat(client, shop, gone_between):
    pid, source = shop
    _ok(_put(client, _overview(client, pid)["waiting"][0]["id"], jpeg()))
    soap = _soap(client, pid)["id"]
    with store.writing() as conn:
        revision = conn.execute("SELECT current_revision_id FROM product WHERE id = ?", (soap,)).fetchone()[0]
        conn.execute("INSERT INTO profile_revision (id, portfolio_id, rev, body, created_at, created_by) "
                     "VALUES ('pr', ?, 1, '{}', 'now', 'test')", (pid,))
        conn.execute("INSERT INTO run (id, portfolio_id, title, state, profile_revision_id, settings, created_at, updated_at) "
                     "VALUES ('r1', ?, 'Run', 'running', 'pr', '{}', 'now', 'now')", (pid,))
        conn.execute("INSERT INTO task (id, run_id, product_id, product_revision_id, sort, state, chat_id, updated_at) "
                     "VALUES ('t1', 'r1', ?, ?, 0, 'running', 'old', 'now')", (soap, revision))
    private = {**MAPPING, "columns": {**MAPPING["columns"], "Photo": {"field": "private"}}}
    rows = _csv("1,Soap,https://cdn.example.com/v1/soap")
    if gone_between:
        without = {**MAPPING, "columns": {k: v for k, v in MAPPING["columns"].items() if k != "Photo"}}
        _import(client, pid, b"No,Name\n1,Soap\n", without, source)
    # A worker that is building holds it already: the import waits for it.
    up = _ok(client.post(f"{API}/portfolios/{pid}/uploads", headers=H,
                         json={"file": "l.csv", "data_b64": base64.b64encode(rows).decode()}))
    r = client.post(f"{API}/portfolios/{pid}/import", headers=H,
                    json={"upload_id": up["upload_id"], "source_id": source, "mapping": private})
    assert r.json()["error"]["code"] == "orchestration_busy" and _soap(client, pid)["photo"]
    with store.writing() as conn:
        conn.execute("UPDATE task SET state = 'interrupted'")
    _import(client, pid, rows, private, source)
    with store.reading() as conn:
        assert conn.execute("SELECT chat_id FROM task").fetchone()[0] is None


def test_deleting_the_portfolio_removes_its_photos_and_storage_counts_them(client, shop):
    pid, _ = shop
    _ok(_put(client, _overview(client, pid)["waiting"][0]["id"], jpeg()))
    assert _ok(client.get(f"{API}/storage", headers=H))["photos"] == {"bytes": len(jpeg()), "count": 1}
    _ok(client.post(f"{API}/portfolios/{pid}/delete", headers=H))
    assert list(photos.folder().iterdir()) == []
    with store.reading() as conn:
        assert conn.execute("SELECT COUNT(*) FROM product_photo").fetchone()[0] == 0


def test_the_address_is_no_key(client, shop):
    pid, _ = shop
    up = _ok(client.post(f"{API}/portfolios/{pid}/uploads", json={"file": "l.csv", "data_b64": base64.b64encode(_csv("1,A,https://x.example/a")).decode()},
                         headers=H))
    r = client.post(f"{API}/portfolios/{pid}/preview",
                    json={"upload_id": up["upload_id"], "mapping": {**MAPPING, "key": ["photo_url"]}}, headers=H)
    assert r.json()["error"]["code"] == "mapping_invalid"
