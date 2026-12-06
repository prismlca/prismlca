"""The split path (engine/lca_split.py): scores from a background factorised once agree with the full path, follow
every change, and step aside — visibly — wherever they cannot vouch for the result."""
from __future__ import annotations

import threading

import pytest

from prism_lca.engine import calc_jobs, commands, lca, lca_cache, lca_split, model, param_window
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.guardrails import set_read_only
from prism_lca.engine.library import LIBRARY_DB
from prism_lca.errors import PrismError

GWP = ("t", "gwp")
LAND = ("t", "land")
METHODS = [GWP, LAND]
TOL = 1e-9


def _process(db, code, production=1.0, inputs=(), emissions=(), substitutes=()):
    exchanges = [{"input": (db, code), "amount": production, "type": "production"}]
    exchanges += [{"input": key, "amount": amount, "type": "technosphere"} for key, amount in inputs]
    exchanges += [{"input": ("bio", f), "amount": amount, "type": "biosphere"} for f, amount in emissions]
    exchanges += [{"input": key, "amount": amount, "type": "substitution"} for key, amount in substitutes]
    return {(db, code): {"name": code, "unit": "kilogram", "location": "GLO", "exchanges": exchanges}}


@pytest.fixture
def ws(project: str):
    """A background with a loop, a market and a treatment; the library drawing on it; a model with a loop of its
    own, a treatment, an avoided product and a link into the library."""
    bd = get_bd()
    lca_split._reset_for_tests()
    lca_cache._reset_for_tests()
    bd.Database("bio").write({
        ("bio", "co2"): {"name": "CO2", "type": "emission", "unit": "kg"},
        ("bio", "ch4"): {"name": "CH4", "type": "emission", "unit": "kg"},
        ("bio", "land"): {"name": "land", "type": "natural resource", "unit": "m2a"},
    })
    bg = {}
    bg.update(_process("bg", "elec", inputs=[(("bg", "steel"), 0.01)], emissions=[("co2", 0.5)]))
    bg.update(_process("bg", "steel", inputs=[(("bg", "elec"), 2.0)], emissions=[("co2", 1.8), ("land", 0.3)]))
    bg.update(_process("bg", "waste", production=-1.0, inputs=[(("bg", "elec"), 0.1)], emissions=[("ch4", 0.05)]))
    bg.update(_process("bg", "market", inputs=[(("bg", "steel"), 0.6), (("bg", "elec"), 0.4)]))
    bd.Database("bg").write(bg)
    set_read_only("bg", True)  # an imported background
    bd.Database(LIBRARY_DB).write(
        _process(LIBRARY_DB, "part", inputs=[(("bg", "steel"), 0.3)], emissions=[("co2", 0.1)])
    )
    set_read_only(LIBRARY_DB, False)
    m = {}
    m.update(_process("model", "product", inputs=[
        (("model", "part"), 2.0), (("bg", "market"), 0.5), (("bg", "waste"), -0.2), (("model", "treat"), -0.1),
    ], emissions=[("co2", 0.05)], substitutes=[(("bg", "elec"), 0.1)]))
    m.update(_process("model", "part", production=2.0, inputs=[
        ((LIBRARY_DB, "part"), 1.0), (("model", "product"), 0.05)], emissions=[("land", 0.01)]))
    m.update(_process("model", "treat", production=-1.0, inputs=[(("bg", "elec"), 0.3)], emissions=[("co2", 0.2)]))
    bd.Database("model").write(m)
    set_read_only("model", False)
    bd.Method(GWP).write([(("bio", "co2"), 1.0), (("bio", "ch4"), 28.0)])
    bd.Method(LAND).write([(("bio", "land"), 2.0)])
    yield bd
    lca_split._reset_for_tests()
    lca_cache._reset_for_tests()


def _full(db: str, code: str, method=GWP, direct_split: bool = False) -> dict:
    return lca._lcia_full(model.get_activity(db, code), method, 1.0, direct_split)


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= TOL * max(abs(b), 1e-12)


CASES = [("model", "product"), ("model", "part"), ("model", "treat"), (LIBRARY_DB, "part"),
         ("bg", "market"), ("bg", "waste"), ("bg", "elec")]


@pytest.mark.parametrize(("db", "code"), CASES)
def test_split_scores_agree_with_the_full_path(ws, db: str, code: str) -> None:
    for method in METHODS:
        split = lca.compute_lcia(db, code, method)
        full = _full(db, code, method)
        assert split["score"] != 0
        assert _close(split["score"], full["score"]), (method, split["score"], full["score"])
        assert {k: v for k, v in split.items() if k != "score"} == {k: v for k, v in full.items() if k != "score"}
    assert lca_split.stats()["split"] == len(METHODS)
    assert lca_split.stats()["full"] == {}


def test_direct_and_upstream_agree_with_the_full_path(ws) -> None:
    split, full = lca.compute_lcia("model", "product", GWP, direct_split=True), _full("model", "product", GWP, True)
    for key in ("score", "direct", "upstream", "direct_share"):
        assert _close(split[key], full[key]), key


def test_a_family_is_one_split_and_builds_no_full_system(ws) -> None:
    split = lca.compute_multi("model", "product", [list(m) for m in METHODS], direct_split=True)
    assert lca_split.stats()["split"] == 1
    assert not lca_cache._ENTRIES  # the full path never ran
    for row, method in zip(split["results"], METHODS, strict=True):
        full = _full("model", "product", method, direct_split=True)
        assert _close(row["score"], full["score"]) and _close(row["direct"], full["direct"])


def test_an_edit_is_seen_and_the_background_is_not_refactorised(ws) -> None:
    lca.compute_lcia("model", "product", GWP)
    background = next(iter(lca_split._BACKGROUNDS.values()))
    model.ensure_exchange_uids("model")
    act = model.get_activity("model", "product")
    uid = next(ex["prism_uid"] for ex in act.technosphere() if ex.input.key == ("bg", "market"))
    commands.CommandBus().execute(commands.SetExchangeAmountCommand("model", "product", uid, 3.0))
    after = lca.compute_lcia("model", "product", GWP)["score"]
    assert _close(after, _full("model", "product")["score"])
    assert next(iter(lca_split._BACKGROUNDS.values())) is background


def test_two_models_share_one_background(ws, monkeypatch) -> None:
    ws.Database("model2").write(_process("model2", "x", inputs=[(("bg", "steel"), 1.0)]))
    set_read_only("model2", False)
    builds = []
    real = lca_split._build_background
    monkeypatch.setattr(lca_split, "_build_background", lambda *a: builds.append(a[1]) or real(*a))
    for db, code in (("model", "product"), ("model2", "x"), ("model", "product")):
        assert _close(lca.compute_lcia(db, code, GWP)["score"], _full(db, code)["score"])
    assert len(builds) == 1


def test_a_changed_method_is_seen(ws) -> None:
    before = lca.compute_lcia("model", "product", GWP)["score"]
    ws.Method(GWP).write([(("bio", "co2"), 2.0), (("bio", "ch4"), 28.0)])
    lca.invalidate_lca_cache()  # what an edit of a method's factors does (engine/lcia_methods.py)
    after = lca.compute_lcia("model", "product", GWP)["score"]
    assert after != before
    assert _close(after, _full("model", "product")["score"])


def test_factors_read_before_a_method_edit_never_join_a_newer_background(ws, monkeypatch) -> None:
    """A calculation reads a method; the method is edited and another calculation builds the background meanwhile.
    The old factors must not land in that background, where they would outlive the edit."""
    real = lca_split._background_of
    first = []

    def meanwhile(snap):
        if not first:
            first.append(snap)
            ws.Method(GWP).write([(("bio", "co2"), 2.0), (("bio", "ch4"), 28.0)])
            lca.invalidate_lca_cache()
            assert lca_split.scores({model.get_activity("model", "product").id: 1.0}, [LAND]) is not None
        return real(snap)

    monkeypatch.setattr(lca_split, "_background_of", meanwhile)
    lca.compute_lcia("model", "product", GWP)
    assert _reasons() == {"the background changed while it was read": 1}
    after = lca.compute_lcia("model", "product", GWP)["score"]
    assert lca_split.stats()["split"] == 2  # the inner calculation and this one
    assert _close(after, _full("model", "product")["score"])


def test_regionalised_and_repeated_factors_count_as_in_the_full_path(ws) -> None:
    ws.Method(("t", "regional")).write([
        (("bio", "co2"), 1.0), (("bio", "co2"), 0.5), (("bio", "co2"), 9.0, "DE"), (("bio", "land"), 3.0, "DE"),
    ])
    for db, code in (("model", "product"), ("bg", "steel")):
        assert _close(lca.compute_lcia(db, code, ("t", "regional"))["score"], _full(db, code, ("t", "regional"))["score"])


def _reasons() -> dict:
    return lca_split.stats()["full"]


def test_a_caller_that_reads_the_system_takes_the_full_path(ws) -> None:
    seen = []
    lca.compute_lcia("model", "product", GWP, observe=lambda system, m: seen.append(system))
    assert seen and _reasons() == {"the caller reads the solved system": 1}


def test_an_open_window_on_the_model_takes_the_full_path(ws) -> None:
    frame = param_window.open_window("model", "scenario", "test", {}, {})
    try:
        out = lca.compute_lcia("model", "product", GWP)
    finally:
        param_window.close_window(frame, restored=True)
    assert out["score"] == _full("model", "product")["score"]
    assert _reasons() == {"a scenario or sensitivity window is open on the model": 1}
    lca.compute_lcia("bg", "steel", GWP)  # a window on one model leaves the others alone
    assert lca_split.stats()["split"] == 1


def test_direct_of_a_background_dataset_takes_the_full_path(ws) -> None:
    out = lca.compute_lcia("bg", "steel", GWP, direct_split=True)
    assert out["direct"] == _full("bg", "steel", GWP, True)["direct"]
    assert list(_reasons()) == ["direct and upstream of a background dataset are read off the full system"]


def test_without_a_background_the_full_path_computes(ws) -> None:
    ws.Database("alone").write(_process("alone", "x", emissions=[("co2", 2.0)]))
    set_read_only("alone", False)
    assert lca.compute_lcia("alone", "x", GWP)["score"] == pytest.approx(2.0)
    assert _reasons() == {"no background database in the calculation": 1}


def test_a_calculation_without_any_elementary_flow_fails_as_on_the_full_path(ws) -> None:
    """Brightway refuses an empty inventory and the full path explains it; the split must not answer zero."""
    ws.Database("bare").write(_process("bare", "x"))
    set_read_only("bare", True)
    ws.Database("m3").write(_process("m3", "y", inputs=[(("bare", "x"), 1.0)]))
    set_read_only("m3", False)
    with pytest.raises(PrismError) as exc:
        lca.compute_lcia("m3", "y", GWP)
    assert exc.value.code == "no_elementary_flows"
    assert _reasons() == {"no database of the calculation holds an elementary flow": 1}


def test_a_larger_cached_background_does_not_lend_its_flows(ws) -> None:
    """A background that also holds flowing databases answers a smaller one; the flows it holds elsewhere must not
    turn an empty inventory into a zero."""
    ws.Database("bare").write(_process("bare", "x"))
    set_read_only("bare", True)
    ws.Database("mix").write(_process("mix", "y", inputs=[(("bare", "x"), 1.0), (("bg", "elec"), 1.0)]))
    ws.Database("m3").write(_process("m3", "y", inputs=[(("bare", "x"), 1.0)]))
    set_read_only("mix", False)
    set_read_only("m3", False)
    assert _close(lca.compute_lcia("mix", "y", GWP)["score"], _full("mix", "y")["score"])
    assert any({"bare", "bg"} <= key[1] for key in lca_split._BACKGROUNDS)
    with pytest.raises(PrismError) as exc:
        lca.compute_lcia("m3", "y", GWP)
    assert exc.value.code == "no_elementary_flows"


def test_a_background_drawing_on_an_editable_database_takes_the_full_path(ws) -> None:
    ws.Database("editable").write(_process("editable", "e", emissions=[("co2", 1.0)]))
    set_read_only("editable", False)
    ws.Database("bg2").write(_process("bg2", "y", inputs=[(("editable", "e"), 1.0)]))
    set_read_only("bg2", True)
    ws.Database("model3").write(_process("model3", "z", inputs=[(("bg2", "y"), 2.0)]))
    set_read_only("model3", False)
    assert lca.compute_lcia("model3", "z", GWP)["score"] == pytest.approx(2.0)
    assert _reasons() == {'a background draws on the editable database "editable"': 1}


def test_switched_off_takes_the_full_path(ws, monkeypatch) -> None:
    monkeypatch.setattr(lca_split, "ENABLED", False)
    lca.compute_lcia("model", "product", GWP)
    assert _reasons() == {"switched off (PRISM_LCA_SPLIT=0)": 1}


def test_an_unexpected_error_takes_the_full_path(ws, monkeypatch) -> None:
    def broken(*_a, **_k):
        raise ValueError("broken")

    monkeypatch.setattr(lca_split, "_solve", broken)
    out = lca.compute_lcia("model", "product", GWP)
    assert out["score"] == _full("model", "product")["score"]
    assert _reasons() == {"unexpected error (ValueError)": 1}


def test_a_link_to_a_flow_fails_as_on_the_full_path(ws, monkeypatch) -> None:
    ws.Database("odd").write(_process("odd", "o", inputs=[(("bio", "co2"), 1.0), (("bg", "steel"), 1.0)]))
    set_read_only("odd", False)
    with pytest.raises(Exception) as split_error:
        lca.compute_lcia("odd", "o", GWP)
    monkeypatch.setattr(lca_split, "ENABLED", False)
    with pytest.raises(Exception) as full_error:
        lca.compute_lcia("odd", "o", GWP)
    assert type(split_error.value) is type(full_error.value)
    assert "split" not in str(split_error.value)


def test_a_job_computes_on_the_split_path_and_goes_stale_on_an_edit(ws) -> None:
    job = calc_jobs.start("model", "product", [list(m) for m in METHODS], run_in_thread=False)
    assert job.state == "done" and job.done == len(METHODS)
    for row, method in zip(job.results, METHODS, strict=True):
        assert _close(row["score"], _full("model", "product", method)["score"])
    assert {"model", "bg", LIBRARY_DB} <= job.scope
    assert calc_jobs.snapshot(job)["stale"] is False
    commands.CommandBus().execute(commands.SetActivityFieldsCommand("model", "product", {"comment": "edited"}))
    assert calc_jobs.snapshot(job)["stale"] is True


def test_a_job_cancelled_while_it_computed_publishes_nothing(ws, monkeypatch) -> None:
    real = lca.lcia_split

    def cancelled_meanwhile(*args, **kwargs):
        out = real(*args, **kwargs)
        for job in calc_jobs._JOBS.values():
            job.cancel.set()
        return out

    monkeypatch.setattr(lca, "lcia_split", cancelled_meanwhile)
    job = calc_jobs.start("model", "product", [list(m) for m in METHODS], run_in_thread=False)
    assert job.state == "cancelled" and job.results == [] and job.done == 0


def test_a_processed_model_does_not_wait_for_a_full_calculation(ws) -> None:
    """A long full calculation holds the LCA lock; a split score of a processed model is read without it."""
    lca.compute_lcia("model", "product", GWP)  # processes and builds the background
    holding, release = threading.Event(), threading.Event()

    def long_full_calculation():
        with lca._LCA_LOCK:
            holding.set()
            release.wait(30)

    holder = threading.Thread(target=long_full_calculation)
    holder.start()
    holding.wait(10)
    try:
        out: list[float] = []
        worker = threading.Thread(target=lambda: out.append(lca.compute_lcia("model", "part", GWP)["score"]))
        worker.start()
        worker.join(20)
        assert out, "the split path waited for the LCA lock"
    finally:
        release.set()
        holder.join(10)


def test_a_changed_model_waits_for_a_writer_of_the_lca_lock(ws) -> None:
    """Something to process waits for a holder that may write: no processing under a parameter recalculation."""
    lca.compute_lcia("model", "product", GWP)
    commands.CommandBus().execute(commands.SetActivityFieldsCommand("model", "part", {"comment": "edited"}))
    assert ws.databases["model"].get("dirty")
    holding, release = threading.Event(), threading.Event()

    def writer():
        with lca._LCA_LOCK:
            holding.set()
            release.wait(30)

    holder = threading.Thread(target=writer)
    holder.start()
    holding.wait(10)
    out: list[float] = []
    worker = threading.Thread(target=lambda: out.append(lca.compute_lcia("model", "product", GWP)["score"]))
    worker.start()
    worker.join(0.5)
    assert not out  # waits for the lock
    release.set()
    worker.join(20)
    holder.join(10)
    assert out and _close(out[0], _full("model", "product")["score"])


def _edit_comment(text: str) -> None:
    commands.CommandBus().execute(commands.SetActivityFieldsCommand("model", "part", {"comment": text}))
    assert get_bd().databases["model"].get("dirty")


def test_a_changed_model_is_processed_beside_a_calculation_that_only_reads(ws) -> None:
    """A holder that only reads (a contribution tree, a hotspot matrix) does not hold up processing an edited model."""
    lca.compute_lcia("model", "product", GWP)
    _edit_comment("edited")
    holding, release = threading.Event(), threading.Event()

    def reader():
        with lca._LCA_LOCK.reading():
            holding.set()
            release.wait(30)

    holder = threading.Thread(target=reader)
    holder.start()
    assert holding.wait(10)
    try:
        out: list[float] = []
        worker = threading.Thread(target=lambda: out.append(lca.compute_lcia("model", "product", GWP)["score"]))
        worker.start()
        worker.join(20)
        assert out, "the split path waited for a calculation that only reads"
        assert not ws.databases["model"].get("dirty")  # processed beside it
        assert lca_split.stats()["split"] == 2 and not _reasons()
    finally:
        release.set()
        holder.join(10)
    assert _close(out[0], _full("model", "product")["score"])


def test_a_contribution_tree_does_not_hold_up_a_score_after_an_edit(ws, monkeypatch) -> None:
    """The real analysis, held in the middle of its traversal: a score after an edit of another model is read beside it."""
    lca.compute_lcia("model", "product", GWP)
    inside, release = threading.Event(), threading.Event()
    real = lca._adjoint_unit_impacts

    def slow_adjoint(system, cf_by_method):
        inside.set()
        release.wait(30)
        return real(system, cf_by_method)

    monkeypatch.setattr(lca, "_adjoint_unit_impacts", slow_adjoint)
    trees: list[dict] = []
    tree = threading.Thread(target=lambda: trees.append(lca.contribution(LIBRARY_DB, "part", GWP)))
    tree.start()
    assert inside.wait(20)
    try:
        _edit_comment("edited beside a tree")
        out: list[float] = []
        worker = threading.Thread(target=lambda: out.append(lca.compute_lcia("model", "product", GWP)["score"]))
        worker.start()
        worker.join(20)
        assert out, "the score after an edit waited for the contribution tree"
    finally:
        release.set()
        tree.join(20)
    assert trees and _close(out[0], _full("model", "product")["score"])


def test_a_window_under_a_reading_hold_is_refused(ws) -> None:
    """A window writes the model outside the project lock; under a reading hold the split path could process it."""
    with lca._LCA_LOCK.reading():
        with pytest.raises(RuntimeError, match="reading hold"):
            param_window.open_window("model", "scenario", "test", {}, {})
        assert not param_window.open_databases()
        with lca._LCA_LOCK:  # widened for the window's span, as a scenario inside a breakdown does
            frame = param_window.open_window("model", "scenario", "test", {}, {})
            param_window.close_window(frame, restored=True)


def test_the_demand_sign_is_read_with_the_matrices(ws) -> None:
    """A scenario window may flip a reference flow while a calculation waits for it: the sign of the demand is read
    after the wait, with the matrices, not from the window's state."""
    lca.compute_lcia("model", "product", GWP)
    production = next(iter(model.get_activity("model", "product").production()))
    holding, release = threading.Event(), threading.Event()

    def window():
        with lca._LCA_LOCK:
            production["amount"] = -1.0  # an applied scenario
            production.save()
            holding.set()
            release.wait(30)
            production["amount"] = 1.0  # and its restore
            production.save()

    holder = threading.Thread(target=window)
    holder.start()
    holding.wait(10)
    out: list[float] = []
    worker = threading.Thread(target=lambda: out.append(lca.compute_lcia("model", "product", GWP)["score"]))
    worker.start()
    worker.join(0.5)
    assert not out  # the model is marked changed: the calculation waits for the window
    release.set()
    worker.join(20)
    holder.join(10)
    assert out and _close(out[0], _full("model", "product")["score"])


def test_release_frees_the_factorisation(ws, project: str) -> None:
    lca.compute_lcia("model", "product", GWP)
    entry = next(iter(lca_split._BACKGROUNDS.values()))
    held = entry.nbytes()
    assert entry.solver.nbytes() > 0 and held > entry.solver.nbytes()  # the factorisation is counted, and more
    lca_split.release(project)
    assert entry.released and not lca_split._BACKGROUNDS and not lca_split._FOREGROUNDS
    assert entry.solver.nbytes() == 0 and entry.nbytes() < held


def test_the_route_reports_the_paths(ws, client, token) -> None:
    lca.compute_lcia("model", "product", GWP)
    lca.compute_lcia("model", "product", GWP, observe=lambda *_: None)
    body = client.get("/api/v1/calc/split", headers=token).json()
    assert body["split"] == 1 and body["full"] == {"the caller reads the solved system": 1}
    assert body["backgrounds"][0]["databases"] == ["bg", "bio"]
