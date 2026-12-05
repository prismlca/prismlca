"""A calculation reads only its hull (engine/lca_inputs.py), keeps its factorised system per hull
(engine/lca_cache.py) and is invalidated only by a change inside it (engine/lca_generation.py): with many
models, a write in one leaves the others' systems, backlogs and jobs alone."""
from __future__ import annotations

import threading

import pytest

from prism_lca.engine import commands, lca, lca_cache, lca_generation, lca_inputs
from prism_lca.engine.bootstrap import get_bd

GWP = ("t", "gwp")
GWP2 = ("t", "gwp2")


@pytest.fixture
def models(project: str):
    """bio ← lib.x (1 kg CO2) ← A.p (2 x + 0.1) and B.q (3 x); C.r (5 kg CO2) stands alone."""
    bd = get_bd()
    lca_cache._reset_for_tests()
    bd.Database("bio").write({("bio", "co2"): {"name": "CO2", "type": "emission", "unit": "kg"}})
    bd.Database("lib").write({("lib", "x"): {"name": "x", "unit": "kg", "exchanges": [
        {"input": ("lib", "x"), "amount": 1, "type": "production"},
        {"input": ("bio", "co2"), "amount": 1.0, "type": "biosphere"}]}})
    bd.Database("A").write({("A", "p"): {"name": "p", "unit": "kg", "exchanges": [
        {"input": ("A", "p"), "amount": 1, "type": "production"},
        {"input": ("lib", "x"), "amount": 2.0, "type": "technosphere"},
        {"input": ("bio", "co2"), "amount": 0.1, "type": "biosphere"}]}})
    bd.Database("B").write({("B", "q"): {"name": "q", "unit": "kg", "exchanges": [
        {"input": ("B", "q"), "amount": 1, "type": "production"},
        {"input": ("lib", "x"), "amount": 3.0, "type": "technosphere"}]}})
    bd.Database("C").write({("C", "r"): {"name": "r", "unit": "kg", "exchanges": [
        {"input": ("C", "r"), "amount": 1, "type": "production"},
        {"input": ("bio", "co2"), "amount": 5.0, "type": "biosphere"}]}})
    bd.Method(GWP).write([(("bio", "co2"), 1.0)])
    bd.Method(GWP2).write([(("bio", "co2"), 2.0)])
    yield bd
    lca_cache._reset_for_tests()


def _touch(bd, database: str, code: str) -> None:
    """A write Brightway records as a change: the database is dirty afterwards."""
    act = bd.get_activity((database, code))
    act["comment"] = f"edited {act.get('comment', '')}"
    act.save()
    assert bd.databases[database]["dirty"]


def _score(database: str, code: str, method=GWP) -> float:
    return lca.compute_lcia(database, code, list(method))["score"]


def _entry(*seeds: str) -> lca_cache.Entry:
    project = str(get_bd().projects.current)
    return lca_cache._ENTRIES[(project, lca_inputs.hull(set(seeds)))]


def test_a_calculation_processes_only_what_its_demand_reaches(models) -> None:
    _touch(models, "B", "q")
    _touch(models, "C", "r")
    assert _score("A", "p") == pytest.approx(2.1)
    assert models.databases["B"]["dirty"] and models.databases["C"]["dirty"]  # another model's backlog stays
    assert _score("A", "p", GWP2) == pytest.approx(4.2)  # a method switch too
    assert models.databases["B"]["dirty"] and models.databases["C"]["dirty"]


def test_a_link_added_since_the_last_processing_is_followed(models) -> None:
    import bw2calc

    _score("A", "p")
    _touch(models, "C", "r")
    act = models.get_activity(("A", "p"))
    act.new_exchange(input=models.get_activity(("C", "r")), amount=1.0, type="technosphere").save()
    _touch(models, "B", "q")

    assert _score("A", "p") == pytest.approx(7.1)  # 2 x + 0.1 + the 5 of C, reached through the new link
    assert not models.databases["C"]["dirty"] and models.databases["B"]["dirty"]
    assert lca_inputs.hull({"A"}) == {"A", "C", "lib", "bio"}
    reference = bw2calc.LCA({act.id: 1.0}, GWP)  # Brightway's own preparation, which processes everything
    reference.lci()
    reference.lcia()
    assert _score("A", "p") == pytest.approx(reference.score)


def test_each_model_keeps_its_own_system_until_its_own_hull_changes(models) -> None:
    _score("A", "p")
    system_a = _entry("A").lca
    _score("B", "q")
    _score("A", "p")
    assert _entry("A").lca is system_a  # B's calculation did not replace it

    _touch(models, "B", "q")
    _score("A", "p")
    assert _entry("A").lca is system_a  # a write in another model leaves it standing

    _touch(models, "lib", "x")
    _score("A", "p")
    assert _entry("A").lca is not system_a  # a write in what A draws on does not


def test_a_method_switch_keeps_the_factorisation(models) -> None:
    _score("A", "p")
    system_a = _entry("A").lca
    assert _score("A", "p", GWP2) == pytest.approx(4.2)
    assert _entry("A").lca is system_a and _entry("A").method == GWP2


def test_a_background_demand_is_answered_by_a_model_system_that_contains_it(models) -> None:
    _score("A", "p")
    system_a = _entry("A").lca
    assert _score("lib", "x") == pytest.approx(1.0)
    project = str(models.projects.current)
    assert (project, lca_inputs.hull({"lib"})) not in lca_cache._ENTRIES
    assert _entry("A").lca is system_a


def test_slots_and_memory_bound_the_cache(models, monkeypatch) -> None:
    monkeypatch.setattr(lca_cache, "MAX_SLOTS", 2)
    for database, code in (("A", "p"), ("B", "q"), ("C", "r")):
        _score(database, code)
    hulls = [hull for _project, hull in lca_cache._ENTRIES]
    assert hulls == [lca_inputs.hull({"B"}), lca_inputs.hull({"C"})]  # least recently used went first

    monkeypatch.setattr(lca_cache, "MAX_BYTES", 1)
    _score("A", "p")
    assert [hull for _project, hull in lca_cache._ENTRIES] == [lca_inputs.hull({"A"})]  # the newest stays alone


def test_releasing_a_workspace_drops_only_its_systems(models) -> None:
    _score("A", "p")
    project = str(models.projects.current)
    lca_cache.release_cached("another workspace")
    assert lca_cache._ENTRIES
    lca_cache.release_cached(project)
    assert not lca_cache._ENTRIES


def test_the_command_bus_counts_a_change_where_it_wrote(models) -> None:
    from prism_lca.engine.guardrails import set_read_only

    set_read_only("A", False)  # a model the user edits; databases written straight through Brightway are not
    bus = commands.CommandBus()
    stamp_a, stamp_b = lca_generation.model_stamp({"A"}), lca_generation.model_stamp({"B", "lib"})
    with lca_generation.changes() as changed:
        bus.execute(commands.SetActivityFieldsCommand("A", "p", {"comment": "edited"}))
    assert changed == {"A"}
    assert lca_generation.model_stamp({"A"}) != stamp_a
    assert lca_generation.model_stamp({"B", "lib"}) == stamp_b

    stamp_a = lca_generation.model_stamp({"A"})
    bus.undo()
    assert lca_generation.model_stamp({"A"}) != stamp_a
    assert lca_generation.model_stamp({"B", "lib"}) == stamp_b


def test_a_step_that_fails_half_way_still_counts_where_it_wrote(models) -> None:
    stamp_b, stamp_c = lca_generation.model_stamp({"B"}), lca_generation.model_stamp({"C"})
    with pytest.raises(RuntimeError), lca.invalidating_what_changes():
        _touch(models, "B", "q")
        raise RuntimeError("half-way")
    assert lca_generation.model_stamp({"B"}) != stamp_b
    assert lca_generation.model_stamp({"C"}) == stamp_c


def test_an_unnamed_change_moves_every_stamp(models) -> None:
    _score("A", "p")
    stamp_b, entry_a = lca_generation.model_stamp({"B"}), _entry("A")
    lca.invalidate_lca_cache()
    assert lca_generation.model_stamp({"B"}) != stamp_b
    assert entry_a.stamp != lca_generation.factorisation_stamp(entry_a.hull)


def test_a_family_runs_as_one_unit_while_other_models_calculate(models, monkeypatch) -> None:
    for i in range(12):
        models.Method(("fam", f"m{i}")).write([(("bio", "co2"), float(i + 1))])
    family = [["fam", f"m{i}"] for i in range(12)]
    serial = {db: _score(db, code) for db, code in (("B", "q"), ("C", "r"))}
    serial_family = [r["score"] for r in lca.compute_multi("A", "p", family)["results"]]
    lca_cache._reset_for_tests()

    calls: list[tuple[str, frozenset]] = []
    real = lca.get_lca

    def recording(demand, method):  # noqa: ANN001
        calls.append((threading.current_thread().name, lca_inputs.hull(lca_inputs.demand_databases(demand))))
        return real(demand, method)

    monkeypatch.setattr(lca, "get_lca", recording)
    results: dict[str, object] = {}
    errors: list[BaseException] = []

    def run(name, fn):  # noqa: ANN001
        try:
            results[name] = fn()
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=run, name="family", args=("family", lambda: [
        r["score"] for r in lca.compute_multi("A", "p", family)["results"]]))]
    for db, code in (("B", "q"), ("C", "r"), ("B", "q")):
        threads.append(threading.Thread(target=run, name=f"{db}-{len(threads)}",
                                        args=(f"{db}-{len(threads)}", lambda db=db, code=code: _score(db, code))))
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)

    assert not errors
    assert results["family"] == pytest.approx(serial_family)
    for name, value in results.items():
        if name != "family":
            assert value == pytest.approx(serial[name.split("-")[0]])
    at = [i for i, (thread, _hull) in enumerate(calls) if thread == "family"]
    assert len(at) == len(family)
    assert at == list(range(at[0], at[0] + len(family)))  # no other calculation between two of its methods


def test_a_method_switch_that_fails_half_way_is_not_taken_for_done(models, monkeypatch) -> None:
    _score("A", "p")
    system_a = _entry("A").lca

    def broken(self, *_a, **_k):  # noqa: ANN001
        raise RuntimeError("datapackage unreadable")

    monkeypatch.setattr(type(system_a), "switch_method", broken)
    with pytest.raises(RuntimeError):
        _score("A", "p", GWP2)
    monkeypatch.undo()
    assert _score("A", "p") == pytest.approx(2.1)  # switched back, not served as if still GWP
    assert _score("A", "p", GWP2) == pytest.approx(4.2)
