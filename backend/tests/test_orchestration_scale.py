"""Orchestration at the scale of a thousand products: the model index compares the models it is least sure of first
and says what a budget left, a dry run compares each model once and writes its targets at once, and every board
answers a page with complete counts — the review queue, a work order's targets, a run's tasks, the knowledge base,
the product table and the scores. And the indexes that keep those reads off a full scan of the task table."""
from __future__ import annotations

import json
import sqlite3
import typing
from contextlib import contextmanager

import pytest
from maintenance_model import build
from test_orchestration_import import API, ROWS, H, portfolio, products, run_import, xlsx
from test_orchestration_knowledge import _in_hand
from test_orchestration_knowledge import _publish as knowledge_publish
from test_orchestration_knowledge import _setup as knowledge_setup
from test_orchestration_review import SHAMPOOS
from test_orchestration_review import _setup as review_setup
from test_orchestration_work_orders import ELEC, _carry_out, _order
from test_orchestration_work_orders import _setup as order_setup

from prism_lca.engine import model_fingerprint, reservation
from prism_lca.engine._store import now_iso
from prism_lca.engine.bootstrap import get_bd
from prism_lca.orchestration import (
    decisions,
    portfolios,
    review,
    review_routes,
    schema,
    selection,
    store,
    work_orders,
)
from prism_lca.orchestration.model_index import index
from prism_lca.orchestration.model_index.fields import model_context
from prism_lca.orchestration.model_index.filter import compile as fc

CANARY = {"method": ["IPCC 2021", "climate change", "GWP 100a"], "value": 0.2, "unit": "kg CO2-Eq",
          "tolerance": 0.5, "source": "Published PCF"}


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


class _Clock:
    """A clock that moves one second at every look: a budget of 1.5 s is spent after exactly one model."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        self.now += 1.0
        return self.now


def _compared(monkeypatch) -> list[str]:
    """The models compared with their index by the hash from here on, in order — not the ones a stamp took as they
    were."""
    seen: list[str] = []
    real = model_fingerprint.Reader.model_hash_and_reads

    def counting(reader, database):
        seen.append(database)
        return real(reader, database)

    monkeypatch.setattr(model_fingerprint.Reader, "model_hash_and_reads", counting)
    return seen


def _checked() -> dict[str, str | None]:
    with store.reading() as conn:
        return dict(conn.execute("SELECT model, checked_at FROM idx_model").fetchall()) if conn else {}


def _attention(client, n: int) -> tuple[str, list[str], str]:
    """A portfolio of n shampoos whose tasks all need attention: n items in the queue's red group, without
    building a model."""
    pid, by_name = review_setup(client, SHAMPOOS[:n])
    ids = list(by_name.values())
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids, "title": "Autumn"},
                          headers=H))["run"]
    with store.writing() as conn:
        conn.execute("UPDATE task SET state = 'needs_attention', note = 'stuck' WHERE run_id = ?", (run["id"],))
    return pid, ids, run["id"]


# -- the model index ------------------------------------------------------------------------------------------
def test_a_refresh_compares_unindexed_and_changed_models_first_then_the_longest_unchecked(client, token, project,
                                                                                          monkeypatch):
    """Models never indexed or marked as changed are compared first, in the order given; the others follow by when
    they were last compared, oldest first — so a refresh that runs out of time leaves the surest ones. (By the hash:
    none of them keeps a stamp here.)"""
    for db in ("m-a", "m-b", "m-c", "m-d"):
        build(client, token, db=db)
    index.refresh(["m-a", "m-b", "m-c"])
    with store.writing() as conn:
        for db, at in (("m-a", "2026-01-02T18:00:00+00:00"), ("m-b", "2026-01-01T18:00:00+00:00"),
                       ("m-c", "2025-01-01T18:00:00+00:00")):
            conn.execute("UPDATE idx_model SET checked_at = ? WHERE model = ?", (at, db))
        index.mark_stale(conn, "m-c")
        conn.execute("UPDATE idx_model SET stamp = NULL")
    seen = _compared(monkeypatch)
    out = index.refresh(["m-a", "m-b", "m-c", "m-d"])
    assert seen == ["m-c", "m-d", "m-b", "m-a"]
    assert out == {"fresh": 3, "reindexed": 1, "unchecked": 0, "failed": []}


def test_a_budget_leaves_models_unchecked_and_counts_them_and_every_comparison_stamps_its_time(
        client, token, project, monkeypatch):
    """With no time at all a refresh compares nothing and counts every model as unchecked; with time for one it
    compares one, and the next refresh compares the model left (the first it takes by its stamp). Every comparison
    stamps ``checked_at``, whether the model was indexed again or found as it was, by its hash or by its stamp."""
    for db in ("m-a", "m-b"):
        build(client, token, db=db)
    monkeypatch.setattr(index, "time", _Clock())
    seen = _compared(monkeypatch)
    assert index.refresh(["m-a", "m-b"], budget_s=0) == {"fresh": 0, "reindexed": 0, "unchecked": 2, "failed": []}
    assert seen == [] and _checked() == {}
    before = now_iso()
    assert index.refresh(["m-a", "m-b"], budget_s=1.5) == {"fresh": 0, "reindexed": 1, "unchecked": 1,
                                                            "failed": []}
    first = seen[-1]
    assert _checked()[first] >= before
    assert index.refresh(["m-a", "m-b"], budget_s=2.5) == {"fresh": 1, "reindexed": 1, "unchecked": 0,
                                                            "failed": []}
    assert seen[-1] != first  # the model left the first time
    with store.writing() as conn:
        conn.execute("UPDATE idx_model SET checked_at = '2026-01-01T18:00:00+00:00'")
    before = now_iso()
    assert index.refresh(["m-a", "m-b"]) == {"fresh": 2, "reindexed": 0, "unchecked": 0, "failed": []}
    assert all(at >= before for at in _checked().values())


def test_a_model_compared_since_is_taken_as_it_is(client, token, project, monkeypatch):
    """``checked_since``: a model compared at or after that time and not marked as changed is not compared again;
    one compared before it (by its stamp here), or marked as changed since (by its hash), is."""
    for db in ("m-a", "m-b", "m-c"):
        build(client, token, db=db)
    index.refresh(["m-a"])
    since = now_iso()
    index.refresh(["m-b", "m-c"])
    with store.writing() as conn:
        index.mark_stale(conn, "m-c")
    seen = _compared(monkeypatch)
    assert index.refresh(["m-a", "m-b", "m-c"], checked_since=since)["fresh"] == 2
    assert seen == ["m-c"]


@pytest.mark.parametrize("changed", [True, False])
def test_publishing_a_changed_model_leaves_its_index_no_evidence_until_a_refresh(client, project, changed):
    """Publishing a model whose hash differs from the one its index was built at marks the index stale, so a filter
    calls the model unknown until a refresh compares it again; a model published as it was indexed keeps its index."""
    pid, ids = knowledge_setup(client)
    (held,) = _in_hand(client, pid, ids[:1])
    model = held["database"]
    assert index.refresh([model])["reindexed"] == 1
    if changed:  # as if the worker had edited the model after it was indexed
        with store.writing() as conn:
            conn.execute("UPDATE idx_model SET fingerprint = 'as-indexed-before' WHERE model = ?", (model,))
    knowledge_publish(client, held)

    def stale_and_unknown() -> tuple[int, int]:
        with store.reading() as conn:
            stale = conn.execute("SELECT stale FROM idx_model WHERE model = ?", (model,)).fetchone()[0]
            out = fc.evaluate(conn, model_context(), 'inputs.any(material = "plastic")')
        return stale, out["counts"]["unknown"]

    assert stale_and_unknown() == ((1, 1) if changed else (0, 0))
    index.refresh([model])
    assert stale_and_unknown() == (0, 0)


def test_a_preview_compares_within_its_budget_and_a_dry_runs_selection_compares_all(client, token, project,
                                                                                    monkeypatch):
    """The filter preview compares models only within ``PREVIEW_BUDGET_S`` and reports the rest under
    ``index.unchecked``, their products unknown meanwhile; the selection a dry run starts from compares every
    model."""
    pid, _ids = order_setup(client, token)  # three bound models, none indexed yet
    monkeypatch.setattr(index, "time", _Clock())
    monkeypatch.setattr(selection, "PREVIEW_BUDGET_S", 1.5)  # time for one model
    text = 'inputs.any(location = "DE")'
    shown = _ok(client.get(f"{API}/portfolios/{pid}/selection", params={"text": text}, headers=H))
    assert shown["index"] == {"fresh": 0, "reindexed": 1, "unchecked": 2, "failed": []}
    full = selection.select(pid, text)
    assert full["index"] == {"fresh": 1, "reindexed": 2, "unchecked": 0, "failed": []}
    assert full["counts"]["match"] == 3 and shown["counts"]["match"] == 1
    assert shown["counts"]["unknown"] == full["counts"]["unknown"] + 2


def test_previews_over_more_models_than_fit_their_budget_come_to_an_end(client, token, project, monkeypatch):
    """The editor asks again while ``index.unchecked`` is above zero. Each preview compares what its budget allows,
    and a model compared a moment ago is taken as it is by the next one — so the count goes down to zero and the
    editor stops asking, instead of every preview comparing the oldest models again and counting all others as
    still to go. A model published since is compared all the same."""
    pid, _ids = order_setup(client, token)  # three bound models, none indexed yet
    monkeypatch.setattr(index, "time", _Clock())
    monkeypatch.setattr(selection, "PREVIEW_BUDGET_S", 1.5)  # time for one model
    text = 'inputs.any(location = "DE")'

    def preview():
        return _ok(client.get(f"{API}/portfolios/{pid}/selection", params={"text": text}, headers=H))["index"]

    assert [preview()["unchecked"] for _ in range(4)] == [2, 1, 0, 0]
    assert preview() == {"fresh": 0, "reindexed": 0, "unchecked": 0, "failed": []}
    with store.writing() as conn:
        conn.execute("UPDATE idx_model SET stale = 1 WHERE model = (SELECT MIN(model) FROM idx_model)")
    assert preview() == {"fresh": 1, "reindexed": 0, "unchecked": 0, "failed": []}


def test_previews_whose_stamps_alone_spend_the_budget_still_reach_the_hash(client, token, project, monkeypatch):
    """A change every model reads moves every stamp. When comparing the stamps alone spends a preview's budget, a
    stamp found moved is forgotten: the next preview goes on with the stamps left, and once they are all looked at
    the hash compares the models — instead of every preview finding the same moved stamps again and never getting
    to the hash."""
    pid, _ids = order_setup(client, token)  # three bound models
    with store.reading() as conn:
        models = [r[0] for r in conn.execute("SELECT DISTINCT database FROM binding")]
    index.refresh(models)
    with store.reading() as conn:
        reads = [set(json.loads(r[0])) for r in conn.execute("SELECT reads FROM idx_model")]
    shared = min(set.intersection(*reads) & set(get_bd().databases))  # a database every model's hash reads
    get_bd().databases.set_modified(shared)
    with store.writing() as conn:
        conn.execute("UPDATE idx_model SET checked_at = '2026-01-01T18:00:00+00:00'")
    monkeypatch.setattr(index, "time", _Clock())
    monkeypatch.setattr(index, "_STAMP_BATCH", 1)
    monkeypatch.setattr(selection, "PREVIEW_BUDGET_S", 1.5)  # time for one stamp, or for one model's hash
    seen = _compared(monkeypatch)
    text = 'inputs.any(location = "DE")'

    def preview():
        return _ok(client.get(f"{API}/portfolios/{pid}/selection", params={"text": text}, headers=H))["index"]

    assert [preview()["unchecked"] for _ in range(7)] == [3, 3, 3, 2, 1, 0, 0]
    assert sorted(seen) == sorted(models)  # each compared by its hash once, and found as it was
    with store.reading() as conn:
        assert conn.execute("SELECT COUNT(*) FROM idx_model WHERE stamp IS NULL OR stale = 1").fetchone()[0] == 0


# -- work orders ------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text", ['family = "Shampoo"', 'family = "Shampoo" and inputs.any(location = "DE")'])
def test_a_dry_run_compares_each_model_once_and_writes_its_targets_in_one_write(client, token, project,
                                                                                monkeypatch, text):
    """Whether its selection read the models or not, a dry run compares each model with its index exactly once —
    the selection's comparison counts for the targets. After its last comparison it materializes every target
    outside any write and then writes once: the targets, all of them."""
    pid, _ids = order_setup(client, token)
    order = _order(client, pid, selection=text)
    seen = _compared(monkeypatch)
    events: list[str] = []
    real_writing, real_refresh, real_target = store.writing, index.refresh, work_orders._dry_target

    @contextmanager
    def writing(*args, **kwargs):
        events.append("write")
        with real_writing(*args, **kwargs) as conn:
            yield conn

    def refresh(*args, **kwargs):
        out = real_refresh(*args, **kwargs)
        events.append("refreshed")
        return out

    def target(*args, **kwargs):
        events.append("target")
        return real_target(*args, **kwargs)

    monkeypatch.setattr(store, "writing", writing)
    monkeypatch.setattr(index, "refresh", refresh)
    monkeypatch.setattr(work_orders, "_dry_target", target)
    out = _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    assert len(seen) == len(set(seen)) and {"m-mild", "m-kids"} <= set(seen)
    # The product without a model is a target only where the selection reads product fields alone.
    targets = 2 if "inputs" in text else 3
    assert out["dry_run"]["counts"]["would_change"] == 2 and out["targets_total"] == targets
    last = len(events) - 1 - events[::-1].index("refreshed")
    assert events[last + 1:] == ["target"] * targets + ["write"]


@pytest.mark.parametrize("column, value", [
    ("selection", 'product.name = "Shampoo Mild"'),
    ("plan", '{"steps": [{"kind": "set_parameter", "name": "a", "factor": 3}]}'),
])
def test_a_dry_run_refuses_when_its_order_changed_while_it_ran(client, token, project, monkeypatch, column, value):
    """When the order's selection or plan changes while its dry run materializes the targets, the dry run writes
    nothing and answers ``dry_run_outdated``; the earlier dry run stays as it was."""
    pid, _ids = order_setup(client, token)
    order = _order(client, pid)
    first = _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    monkeypatch.setattr(work_orders, "_DRY_BATCH", 1)
    real = work_orders._dry_target
    calls: list[str] = []

    def changing(conn, row, plan, background, b):
        calls.append(row["id"])
        if len(calls) == 2:  # the first batch is done: a person edits the order
            with store.writing() as w:
                w.execute(f"UPDATE work_order SET {column} = ? WHERE id = ?", (value, order["id"]))
        return real(conn, row, plan, background, b)

    monkeypatch.setattr(work_orders, "_dry_target", changing)
    r = client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "dry_run_outdated", r.text
    assert len(calls) == 3  # every batch ran; the final write refused
    now = _ok(client.get(f"{API}/work-orders/{order['id']}", headers=H))
    assert now["dry_run"] == first["dry_run"] and now["dry_run_current"] is False
    assert [t["verdict"] for t in now["targets"]] == [t["verdict"] for t in first["targets"]]


def test_a_work_order_answers_its_first_page_with_complete_counts_and_pages_its_targets(client, token, project,
                                                                                        monkeypatch):
    """A work order comes with at most ``TARGET_PAGE`` targets, ``targets_total``, the counts over all of them and
    how many answered targets wait for a follow-up; its targets route pages them and keeps one verdict, one
    outcome, or the names and models containing ``q``."""
    pid, _ids = order_setup(client, token)
    plan = {"steps": [{"kind": "replace_supplier", "match": {"name": ELEC, "location": "DE"},
                       "replace_with": {"name": ELEC, "location": "*"}}]}
    order = _order(client, pid, plan=plan)
    dry = _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    ids = {t["product_name"]: t["product_id"] for t in dry["targets"]}
    held = reservation.acquire("x")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    _ok(client.post(f"{API}/work-orders/{order['id']}/targets/{ids['Shampoo Mild']}/answer",
                    json={"kind": "option", "database": "bg", "code": "elec-fr"}, headers=run_h))
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    _carry_out(client, token, started["run_id"], run_h)
    _ok(client.post(f"{API}/work-orders/{order['id']}/targets/{ids['Shampoo Kids']}/answer", json={"kind": "skip"},
                    headers=run_h))
    reservation.release(held["token"])

    monkeypatch.setattr(work_orders, "TARGET_PAGE", 2)
    got = _ok(client.get(f"{API}/work-orders/{order['id']}", headers=H))
    assert len(got["targets"]) == 2 and got["targets_total"] == 3
    assert got["counts"] == {"verdict": {"ambiguous": 2, "not_ready": 1},
                             "outcome": {"changed": 1, "needs_decision": 1, "skipped": 1}}
    assert got["answered_waiting"] == 1  # Shampoo Kids: answered, waiting for the follow-up

    def page(**params) -> dict:
        return _ok(client.get(f"{API}/work-orders/{order['id']}/targets", params=params, headers=H))

    every = page(limit=10)
    assert every["total"] == 3 and [t["product_id"] for t in every["targets"][:2]] == [
        t["product_id"] for t in got["targets"]]
    second = page(offset=1, limit=1)
    assert second["targets"] == every["targets"][1:2] and second["total"] == 3
    assert (second["offset"], second["limit"]) == (1, 1)

    def names(**params) -> list[str]:
        out = page(**params)
        assert out["total"] == len(out["targets"])
        return [t["product_name"] for t in out["targets"]]

    assert names(verdict="not_ready") == ["Shampoo New"]
    assert names(outcome="needs_decision") == ["Shampoo Kids"]
    assert names(outcome="changed", verdict="ambiguous") == ["Shampoo Mild"]
    assert names(outcome="changed", verdict="not_ready") == []
    assert names(q="KIDS") == ["Shampoo Kids"]
    assert names(q="m-mild") == ["Shampoo Mild"]  # the model's name counts too
    assert client.get(f"{API}/work-orders/{order['id']}/targets", params={"verdict": "maybe"},
                      headers=H).status_code == 422


# -- review queue, decisions, scores ------------------------------------------------------------------------------
def test_the_review_queue_pages_one_group_and_counts_every_group(client, project):
    """``limit=0`` answers the counts alone; ``group`` and ``offset`` answer that group's slice, in the queue's own
    order, and leave the other groups empty; the counts are complete in every answer. The route takes exactly the
    queue's group names."""
    pid, ids, _run = _attention(client, 5)
    for product_id in ids[:2]:
        _ok(client.put(f"{API}/products/{product_id}/canary", json=CANARY, headers=H))

    def queue(**params) -> dict:
        return _ok(client.get(f"{API}/portfolios/{pid}/review", params=params, headers=H))

    full = queue(limit=200)
    assert len(full["groups"]["red"]) == 5 and len(full["groups"]["canaries"]) == 2
    assert full["counts"]["red"] == 5 and full["counts"]["canaries"] == 2 and full["offset"] == 0
    head = queue(limit=0)
    assert all(items == [] for items in head["groups"].values()) and head["counts"] == full["counts"]
    page = queue(group="red", offset=2, limit=2)
    assert page["groups"]["red"] == full["groups"]["red"][2:4] and page["offset"] == 2
    assert all(items == [] for g, items in page["groups"].items() if g != "red")
    assert page["counts"] == full["counts"]
    assert len(queue()["groups"]["red"]) == min(5, review.GROUP_PAGE)

    hints = typing.get_type_hints(review_routes.review_queue)
    (literal,) = [a for a in typing.get_args(hints["group"]) if a is not type(None)]
    assert set(typing.get_args(literal)) == set(review.GROUPS) == set(full["groups"])
    for group in review.GROUPS:
        assert client.get(f"{API}/portfolios/{pid}/review", params={"group": group}, headers=H).status_code == 200
    assert client.get(f"{API}/portfolios/{pid}/review", params={"group": "green"}, headers=H).status_code == 422


def test_a_decision_names_and_counts_every_product_waiting_for_it(client, project):
    """An answer reaches every product waiting for a decision, so the decision names them all, in the order they
    asked, read in one query; the queue lists the decision with most products first."""
    pid, by_name = review_setup(client, SHAMPOOS[:3])
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(by_name.values()),
                                                                "title": "Autumn"}, headers=H))["run"]
    asked: list[str] = []
    first = None
    for n in range(3):
        task = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
        attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts",
                                  json={"lease": task["lease"], "turn_id": f"t-dec-{n}", "chat_id": f"c{n}"},
                                  headers=H))["id"]
        body = {"question": "Pump dispenser material: PP or HDPE?", "options": ["PP", "HDPE"]}
        need = _ok(client.post(f"{API}/attempts/{attempt}/decisions",
                               json={**body, "same_as": first} if first else body, headers=H))
        first = first or need["id"]
        asked.append(task["product_id"])
    _ok(client.post(f"{API}/attempts/{attempt}/decisions", headers=H, json={
        "question": "Pump dispenser spring material?", "options": ["steel"], "distinct_from": [first]}))
    with store.reading() as conn:
        groups = decisions.open_groups(conn, pid)
    assert [(g["product_count"], len(g["products"])) for g in groups] == [(3, 3), (1, 1)]
    assert [p["id"] for p in groups[0]["products"]] == asked
    queued = _ok(client.get(f"{API}/portfolios/{pid}/review", params={"limit": 0}, headers=H))["decisions"]
    assert [g["product_count"] for g in queued] == [3, 1] and len(queued[0]["products"]) == 3


def test_scores_answer_only_the_products_asked_for(client, project):
    """Scores with repeated ``ids`` answer only those products (an id of no product is ignored); without ids,
    every scored product of the portfolio."""
    pid, ids, _run = _attention(client, 3)
    every = _ok(client.get(f"{API}/portfolios/{pid}/scores", headers=H))["scores"]
    assert set(every) == set(ids)
    some = _ok(client.get(f"{API}/portfolios/{pid}/scores", params=[("ids", ids[0]), ("ids", ids[2]),
                                                                    ("ids", "no-such-product")], headers=H))
    assert set(some["scores"]) == {ids[0], ids[2]}
    assert some["scores"][ids[0]] == every[ids[0]]


# -- knowledge, products, runs, model names ----------------------------------------------------------------------
def test_the_knowledge_list_pages_and_counts_what_followers_left_unseen(client, project):
    """The knowledge list answers one page with the total its search keeps; ``unseen`` counts the followers' entries
    no person has seen, whichever group or search is shown."""
    pid, _ids = knowledge_setup(client)
    topics = ["Cap material", "Bottle colour", "Label paper", "Pump spring", "Box board"]
    made = [_ok(client.post(f"{API}/portfolios/{pid}/knowledge", headers=H, json={"entry": {
        "topic": t, "statement": f"{t}: typical.", "basis": "Typical.", "estimated": True}}))["entry"]["id"]
        for t in topics]
    with store.writing() as conn:
        conn.executemany("UPDATE knowledge SET author_role = 'follower', seen_at = NULL WHERE id = ?",
                         [(k,) for k in made[:2]])

    def listing(**params) -> dict:
        return _ok(client.get(f"{API}/portfolios/{pid}/knowledge", params=params, headers=H))

    every = listing()
    assert (every["total"], every["unseen"], len(every["entries"])) == (5, 2, 5)
    page = listing(offset=1, limit=2)
    assert page["entries"] == every["entries"][1:3] and (page["total"], page["unseen"]) == (5, 2)
    assert (page["offset"], page["limit"]) == (1, 2)
    followers = listing(group="followers")
    assert sorted(e["id"] for e in followers["entries"]) == sorted(made[:2]) and followers["total"] == 2
    found = listing(query="bottle")
    assert [e["id"] for e in found["entries"]] == [made[1]] and (found["total"], found["unseen"]) == (1, 2)
    assert client.get(f"{API}/portfolios/{pid}/knowledge", params={"limit": 0}, headers=H).status_code == 422


def test_select_all_matching_takes_every_matching_id_beyond_the_page(client, project, monkeypatch):
    """``ids_only`` answers the id of every product the filters keep, in the table's order and whatever the page
    size, with the total — at most ``MAX_IDS`` of them."""
    pid = portfolio(client)
    run_import(client, pid, xlsx(ROWS))
    listed = products(client, pid)

    def ids_only(**params) -> dict:
        return _ok(client.get(f"{API}/portfolios/{pid}/products", params={"ids_only": "true", **params}, headers=H))

    assert ids_only(limit=1) == {"total": 3, "ids": [p["id"] for p in listed]}
    assert ids_only(q="shampoo", limit=1) == {"total": 2, "ids": [p["id"] for p in listed
                                                                  if p["name"].startswith("Shampoo")]}
    monkeypatch.setattr(portfolios, "MAX_IDS", 2)
    capped = ids_only()
    assert capped["total"] == 3 and capped["ids"] == [p["id"] for p in listed][:2]


def test_a_runs_board_pages_its_tasks_by_group_and_name_and_reads_the_run_without_them(client, project):
    """A run read with ``tasks=false`` carries its counts per task state and their total, no tasks; its task page
    lists all products or one group of the board, or the names containing ``q`` (wildcards taken literally), one
    page at a time in the run's order."""
    _pid, _ids, run_id = _attention(client, 5)
    tasks = _ok(client.get(f"{API}/runs/{run_id}", headers=H))["tasks"]
    states = ["needs_attention", "finished", "queued", "cancelled", "needs_attention"]
    with store.writing() as conn:
        conn.executemany("UPDATE task SET state = ? WHERE id = ?", [(s, t["id"]) for s, t in zip(states, tasks,
                                                                                                    strict=True)])
    bare = _ok(client.get(f"{API}/runs/{run_id}", params={"tasks": "false"}, headers=H))
    assert "tasks" not in bare and bare["total"] == 5
    assert bare["counts"] == {"needs_attention": 2, "finished": 1, "queued": 1, "cancelled": 1}

    def page(**params) -> dict:
        return _ok(client.get(f"{API}/runs/{run_id}/tasks", params=params, headers=H))

    every = page()
    order = [t["id"] for t in tasks]
    assert [t["id"] for t in every["tasks"]] == order and every["total"] == 5
    assert [t["id"] for t in page(show="attention")["tasks"]] == [order[0], order[4]]
    assert [t["id"] for t in page(show="waiting")["tasks"]] == [order[2]]
    assert [t["id"] for t in page(show="other")["tasks"]] == [order[3]]
    second = page(offset=1, limit=2)
    assert [t["id"] for t in second["tasks"]] == order[1:3] and second["total"] == 5
    named = page(q=tasks[2]["product_name"].upper())
    assert [t["id"] for t in named["tasks"]] == [order[2]] and named["total"] == 1
    assert page(q="%")["total"] == 0 and page(q="_")["total"] == 0
    assert page(show="attention", q=tasks[2]["product_name"])["total"] == 0
    assert client.get(f"{API}/runs/{run_id}/tasks", params={"show": "busy"}, headers=H).status_code == 422
    assert client.get(f"{API}/runs/no-such-run/tasks", headers=H).status_code == 404


def test_model_names_that_fold_to_the_same_start(client, project):
    """``model-names`` answers the workspace's models whose names, lower case and cut to letters and digits, start
    like the base does: the names a new model named like it could clash with."""
    bd = get_bd()
    for name in ("Shampoo Mild", "Shampoo Mild 2", "shampoo_mild_refill", "Shampoo Kids", "Hand soap"):
        bd.Database(name).register()
    out = _ok(client.get(f"{API}/model-names", params={"base": "SHAMPOO-mild"}, headers=H))
    assert sorted(out["names"]) == ["Shampoo Mild", "Shampoo Mild 2", "shampoo_mild_refill"]
    assert client.get(f"{API}/model-names", params={"base": ""}, headers=H).status_code == 422


# -- indexes ----------------------------------------------------------------------------------------------------
INDEXES = {"task_product", "task_binding", "task_run_state", "assumption_task", "operation_task", "ledger_task",
           "decision_need_task", "binding_database", "accepted_result_binding", "knowledge_use_knowledge",
           "product_family", "event_kind", "idx_model_checked"}


def test_the_lookups_of_large_portfolios_have_their_indexes():
    """A store brought to the current schema has the indexes for the lookups by product, task, binding and model,
    and ``idx_model`` its ``checked_at``."""
    conn = sqlite3.connect(":memory:", isolation_level=None)
    try:
        schema.migrate(conn)
        names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'index'")}
        columns = {r[1] for r in conn.execute("PRAGMA table_info(idx_model)")}
    finally:
        conn.close()
    assert INDEXES <= names, INDEXES - names
    assert "checked_at" in columns


def test_the_queue_and_the_task_page_search_the_task_table_by_an_index(client, project, monkeypatch):
    """The read of each product's latest task (review.py) and a run's task page (runs.py) find their tasks through
    an index: SQLite searches the task table instead of scanning it, as the statements are actually sent."""
    pid, _ids, run_id = _attention(client, 3)
    sent: list[str] = []
    real_open = store._open

    def tracing(path):
        conn = real_open(path)
        conn.set_trace_callback(sent.append)
        return conn

    monkeypatch.setattr(store, "_open", tracing)
    _ok(client.get(f"{API}/portfolios/{pid}/review", headers=H))
    _ok(client.get(f"{API}/runs/{run_id}/tasks", params={"show": "attention", "q": "shampoo"}, headers=H))
    monkeypatch.setattr(store, "_open", real_open)
    latest = [s for s in sent if "ROW_NUMBER() OVER (PARTITION BY t.product_id" in s]
    paged = [s for s in sent if "FROM task t" in s and "ORDER BY t.sort LIMIT" in s]
    assert latest and paged
    with store.reading() as conn:
        for sql in latest + paged:
            plan = [r["detail"] for r in conn.execute("EXPLAIN QUERY PLAN " + sql)]
            on_task = [p for p in plan if p.split()[:2] in (["SCAN", "t"], ["SEARCH", "t"])]
            assert on_task and all(p.startswith("SEARCH t ") and "INDEX" in p for p in on_task), plan
