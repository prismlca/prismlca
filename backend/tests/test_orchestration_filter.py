"""The filter language (orchestration/model_index/filter/, filter_fields.py): grammar, types, three values after
Kleene, list predicates that never answer "no" for want of evidence, and the security contract.

Runs on an in-memory store with the orchestration schema, filled by hand — the index rows are what a refresh would
write; building them from a real model is test_orchestration_model_index.py's job.
"""
from __future__ import annotations

import json
import sqlite3

import pytest

from prism_lca.errors import PrismError
from prism_lca.orchestration import filter_fields, schema
from prism_lca.orchestration.model_index import fields as fields_module
from prism_lca.orchestration.model_index.fields import model_context, process_context
from prism_lca.orchestration.model_index.filter import compile as fc
from prism_lca.orchestration.model_index.filter import parser as p

PID = "pf1"
GWP = ["IPCC 2021", "climate change", "GWP100"]


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:", isolation_level=None)
    conn.row_factory = sqlite3.Row
    schema.migrate(conn)
    conn.execute("INSERT INTO portfolio (id, name, created_at) VALUES (?, 'P', '2026-01-01')", (PID,))
    nodes = [("n-root", None, "Personal care"), ("n-hair", "n-root", "Hair"), ("n-home", None, "Home")]
    for nid, parent, name in nodes:
        conn.execute("INSERT INTO tree_node (id, portfolio_id, parent_id, name) VALUES (?, ?, ?, ?)",
                     (nid, PID, parent, name))
    return conn


def _product(conn, key, *, name=None, family=None, node=None, volume=None, mass=None, model=None, state="accepted",
             built_rev=None, extra=None) -> str:
    pid = f"p-{key}"
    normalized: dict = {"name": name or key, **(extra or {})}
    if volume is not None:
        normalized["volume"] = {"value": volume, "unit": "l"}
    if mass is not None:
        normalized["mass_net"] = {"value": mass, "unit": "kg"}
    rev = f"r-{key}"
    conn.execute("INSERT INTO product (id, portfolio_id, source_id, external_key, node_id, family_key, "
                 "current_revision_id) VALUES (?, ?, 's', ?, ?, ?, ?)", (pid, PID, key, node, family, rev))
    conn.execute("INSERT INTO product_revision (id, product_id, snapshot_id, content_hash, raw, normalized, provenance, "
                 "created_at) VALUES (?, ?, 'snap', 'h', '{}', ?, '{}', '2026-01-01')", (rev, pid, json.dumps(normalized)))
    if model:
        conn.execute("INSERT INTO binding (id, product_id, database, birth, state, product_revision_id, updated_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, '2026-01-01')", (f"b-{key}", pid, model, f"birth-{key}", state,
                                                                 built_rev or rev))
    return pid


def _index(conn, model, inputs, *, stale=0, tags=()):
    conn.execute("INSERT INTO idx_model (model, fingerprint, stale, processes, indexed_at) VALUES (?, ?, ?, 1, 'x')",
                 (model, f"fp-{model}", stale))
    conn.execute("INSERT INTO idx_process (model, code, name, location, is_reference) VALUES (?, 'ref', ?, 'DE', 1)",
                 (model, model))
    for i in inputs:
        row = {"uid": None, "is_reference": 1, "boundary": 1, "input_db": "ecoinvent", "input_code": "x",
               "input_name": None, "input_product": None, "input_location": None, "cpc": None, "material": None,
               "amount": 1.0, "formula": None, "unit": "kilogram", **i}
        conn.execute("INSERT INTO idx_input (model, process_code, uid, is_reference, boundary, input_db, input_code, "
                     "input_name, input_product, input_location, cpc, material, amount, formula, unit) "
                     "VALUES (?, 'ref', :uid, :is_reference, :boundary, :input_db, :input_code, :input_name, "
                     ":input_product, :input_location, :cpc, :material, :amount, :formula, :unit)".replace("?", ":m"),
                     {"m": model, **row})
    for dim, value in tags:
        conn.execute("INSERT INTO idx_tag (model, process_code, dimension, value) VALUES (?, 'ref', ?, ?)",
                     (model, dim, value))


@pytest.fixture()
def conn(monkeypatch):
    c = _conn()
    # The review is not what these tests are about: a fixed light and priority per product.
    review = {"p-s1": ("red", 85, 40), "p-s2": ("green", 10, 90), "p-s3": ("yellow", 55, 82)}

    def prepare(portfolio_id):
        def fill(conn):
            conn.execute("CREATE TEMP TABLE IF NOT EXISTS filter_review "
                         "(product_id TEXT PRIMARY KEY, light TEXT, priority REAL, self_score REAL)")
            conn.execute("DELETE FROM temp.filter_review")
            for pid, (light, prio, score) in review.items():
                conn.execute("INSERT INTO temp.filter_review VALUES (?, ?, ?, ?)", (pid, light, prio, score))
        return fill

    monkeypatch.setattr(filter_fields, "_prepare_review", prepare)
    _product(c, "s1", name="Shampoo mild 250", family="Shampoo", node="n-hair", volume=0.25, model="M1")
    _product(c, "s2", name="Shampoo big", family="Shampoo", node="n-hair", volume=0.5, model="M2", state="needs_review")
    _product(c, "s3", name="Shampoo travel", family="Shampoo", node="n-hair", volume=0.1, model="M3", state="stale",
             built_rev="r-old")
    _product(c, "h1", name="Hand soap", family="Hand soap", node="n-root", model="M4")
    _product(c, "x1", name="Cleaner", family=None, node=None)
    _index(c, "M1", [{"input_name": "electricity, low voltage", "input_location": "DE", "cpc": "17100",
                      "material": "electricity"},
                     {"input_name": "polyethylene, high density, granulate", "input_location": "RER", "cpc": "34711",
                      "material": "plastic"}], tags=[("phase", "use")])
    _index(c, "M2", [{"input_name": "electricity, low voltage", "input_location": "FR", "cpc": "17100",
                      "material": "electricity"}])
    _index(c, "M3", [{"input_name": "polyethylene terephthalate, granulate", "cpc": None, "material": None}])
    _index(c, "M4", [{"input_name": "glass bottle", "material": "glass", "cpc": "37190"}], stale=1)
    c.execute("INSERT INTO knowledge_use (knowledge_id, version, binding_id, attempt_id) VALUES ('K-0042', 1, 'b-s1', 'a')")
    return c


def _eval(conn, text):
    out = fc.evaluate(conn, filter_fields.product_context(PID), text)
    return out


def _ids(out, verdict="match"):
    if verdict == "match":
        return sorted(i.removeprefix("p-") for i in out["ids"])
    return sorted(u["id"].removeprefix("p-") for u in out["unknown"])


# -- the examples the concept gives ----------------------------------------------------------------------
def test_family_and_volume(conn):
    out = _eval(conn, 'family = "Shampoo" and product.volume >= 0.25 l')
    assert _ids(out) == ["s1", "s2"]
    # Hand soap has no volume, but it is no shampoo: false AND unknown is false, not unknown.
    assert "h1" not in _ids(out, "unknown")
    # The cleaner has neither a family nor a volume: unknown AND unknown stays unknown.
    assert out["counts"] == {"match": 2, "no": 2, "unknown": 1}


def test_volume_in_another_unit_is_converted():
    conn = _conn()
    _product(conn, "a", volume=0.25)
    out = fc.evaluate(conn, filter_fields.product_context(PID), "product.volume = 250 ml")
    assert out["ids"] == ["p-a"]


def test_descendant_of_and_boundary_plastic(conn):
    out = _eval(conn, 'portfolio.descendant_of("Personal care") and inputs.any(scope="boundary", material="plastic")')
    assert _ids(out) == ["s1"]
    # M3's PET input has no CPC: plastic is unknown for it, so the product is undecidable, not a "no".
    assert "s3" in _ids(out, "unknown")
    # M4 changed since it was indexed: its rows are no evidence, even for a glass input.
    assert "h1" in _ids(out, "unknown")
    # The cleaner is not in the tree: unknown, never a quiet no.
    assert "x1" not in _ids(out)


def test_boundary_electricity_location_and_status(conn):
    out = _eval(conn, 'inputs.any(scope="boundary", name contains "electricity, low voltage", location="DE") '
                      'and status in ["accepted", "needs_review"]')
    assert _ids(out) == ["s1"]
    assert "s2" not in _ids(out, "unknown")  # FR electricity: a known no


def test_uses_knowledge(conn):
    out = _eval(conn, 'uses_knowledge("K-0042")')
    assert _ids(out) == ["s1"]
    assert "x1" in _ids(out, "unknown")  # no model: whether it would use the entry is unknown


def test_light_or_score_and_priority(conn):
    out = _eval(conn, 'light = "red" or (self_score >= 80 and priority >= 50)')
    assert _ids(out) == ["s1", "s3"]
    assert sorted(_ids(out, "unknown")) == ["h1", "x1"]  # not published: no light, no priority


# -- three values ----------------------------------------------------------------------------------------
def test_not_of_a_list_predicate_never_selects_missing_evidence(conn):
    out = _eval(conn, 'not inputs.any(material = "plastic")')
    # M2 is complete and has no plastic: a true "not". M3 has an input of unknown material, M4 is stale,
    # the cleaner has no model: all three unknown — none of them is selected.
    assert _ids(out) == ["s2"]
    assert sorted(_ids(out, "unknown")) == ["h1", "s3", "x1"]


def test_a_known_false_part_makes_an_item_false_whatever_else_is_missing(conn):
    # M3's only input has no CPC (material unknown) but its name is not electricity: the item is false.
    out = _eval(conn, 'inputs.any(name contains "electricity", material = "electricity")')
    assert "s3" not in _ids(out, "unknown")
    assert _ids(out) == ["s1", "s2"]


def test_a_stale_model_is_unknown_even_where_its_old_rows_would_match(conn):
    out = _eval(conn, 'inputs.any(material = "glass")')
    assert _ids(out) == []
    assert "h1" in _ids(out, "unknown")
    reasons = next(u["reasons"] for u in out["unknown"] if u["id"] == "p-h1")
    assert any("not indexed since its last change" in r for r in reasons)


def test_not_equal_and_not_stay_three_valued(conn):
    out = _eval(conn, 'family != "Shampoo"')
    assert _ids(out) == ["h1"]
    assert _ids(out, "unknown") == ["x1"]
    out = _eval(conn, 'not (family = "Shampoo")')
    assert _ids(out) == ["h1"] and _ids(out, "unknown") == ["x1"]


def test_unknown_or_true_is_true_and_is_unknown_tests_for_missing(conn):
    out = _eval(conn, 'product.volume > 1 l or family = "Hand soap"')
    assert _ids(out) == ["h1"]
    out = _eval(conn, "product.volume is unknown")
    assert _ids(out) == ["h1", "x1"]
    out = _eval(conn, "product.mass is not unknown")
    assert _ids(out) == []


def test_source_changed(conn):
    out = _eval(conn, "source_changed")
    assert _ids(out) == ["s3"]
    assert _ids(out, "unknown") == ["x1"]


def test_result_is_unknown_unless_model_and_method_are_both_as_they_are(conn, monkeypatch):
    from prism_lca.engine import model_fingerprint

    monkeypatch.setattr(model_fingerprint, "methods_digest", lambda methods: "mh-now")
    key = json.dumps(GWP)
    for model, model_hash, method_hash, score in (("M1", "fp-M1", "mh-now", 3.0), ("M2", "fp-old", "mh-now", 9.0),
                                                  ("M3", "fp-M3", "mh-then", 9.0)):
        conn.execute("INSERT INTO idx_result (model, scenario, demand, method, score, unit, fingerprint, computed_at, "
                     "model_hash, method_hash) VALUES (?, '', '{}', ?, ?, 'kg', 'f', 'x', ?, ?)",
                     (model, key, score, model_hash, method_hash))
    out = _eval(conn, 'result("IPCC 2021, climate change, GWP100") > 1')
    assert _ids(out) == ["s1"]
    # M2's result is of an older model state, M3's of an older method: unknown, never the old number.
    assert {"s2", "s3"} <= set(_ids(out, "unknown"))


def test_process_context_for_exceptions(conn):
    ctx = process_context("M1")
    out = fc.evaluate(conn, ctx, 'process.inputs.any(material = "plastic")')
    assert out["ids"] == ["ref"]
    out = fc.evaluate(conn, ctx, 'process.tags.any(dimension = "phase", value = "use") and process.is_reference')
    assert out["ids"] == ["ref"]


def test_model_context(conn):
    out = fc.evaluate(conn, model_context(), 'inputs.any(cpc = "171")')
    assert sorted(out["ids"]) == ["M1", "M2"]


# -- types -----------------------------------------------------------------------------------------------
@pytest.mark.parametrize("text, fragment", [
    ("product.mass > product.volume", "no density"),
    ("product.volume > 250", "with its unit"),
    ('product.name < "b"', "not with <"),
    ('status = "done"', "not one of the values"),
    ("family", "not a yes/no"),
    ('unknown_field = "x"', "Unknown field"),
    ('inputs.any(colour = "red")', "no attribute"),
    ('inputs.any(scope = "everywhere")', "one of: reference, boundary"),
    ("result", "needs its argument"),
    ('uses_knowledge("K-1", "K-2")', "takes 1 value"),
    ("light = 1", "compares a text with a number"),
])
def test_type_errors_are_sentences(conn, text, fragment):
    with pytest.raises(PrismError) as err:
        fc.compile_filter(text, filter_fields.product_context(PID))
    assert err.value.code == "filter_type"
    assert fragment in str(err.value)


# -- the grammar and the security contract ----------------------------------------------------------------
def test_parse_shapes():
    tree = p.parse('not a.b = "x" and (c in [1, 2] or d(e >= 2 kg, f contains "y"))')
    assert isinstance(tree, p.BoolOp) and tree.op == "and"
    assert isinstance(tree.items[0], p.Not)
    call = tree.items[1].items[1]
    assert isinstance(call, p.Call) and call.dotted == "d"
    assert [a.name for a in call.args] == ["e", "f"]
    assert call.args[0].value == p.Number(call.args[0].value.pos, 2.0, "kg")


@pytest.mark.parametrize("text", ['family = "Sham', "family = = 1", "(family", "family = 1 kgs", "a b",
                                  'family = "x" and', "inputs.any(", '"a" "b"'])
def test_syntax_errors_carry_the_position(text):
    with pytest.raises(PrismError) as err:
        p.parse(text)
    assert err.value.code == "filter_syntax"
    assert "position" in (err.value.details or {})


def test_limits():
    with pytest.raises(PrismError, match="2000"):
        p.parse("a = 1 or " * 300 + "a = 1")
    with pytest.raises(PrismError, match="deep"):
        p.parse("(" * 13 + "a = 1" + ")" * 13)
    p.parse("(" * 11 + "a = 1" + ")" * 11)
    with pytest.raises(PrismError, match="50"):
        p.parse("a in [" + ", ".join(str(i) for i in range(51)) + "]")


def test_contains_escapes_like_wildcards_backslash_first(conn):
    _product(conn, "w1", name="50% off_now")
    _product(conn, "w2", name="500 offXnow")
    _product(conn, "w3", name=r"back\slash")
    assert _ids(_eval(conn, 'product.name contains "50% off_"')) == ["w1"]
    assert _ids(_eval(conn, r'product.name contains "k\\s"')) == ["w3"]
    assert fc._escape_like("a\\%_") == "%a\\\\\\%\\_%"


def test_values_are_bound_never_spliced(conn):
    compiled = fc.compile_filter('family = "x\' OR 1=1 --"', filter_fields.product_context(PID))
    assert "OR 1=1" not in compiled.sql
    assert "x' OR 1=1 --" in compiled.params
    assert _ids(_eval(conn, 'family = "x\' OR 1=1 --"')) == []


def test_product_field_path_is_bound_and_cannot_leave_the_record(conn):
    _product(conn, "g1", extra={"gtin": "4001"})
    assert _ids(_eval(conn, 'product.field("gtin") = "4001"')) == ["g1"]
    assert _ids(_eval(conn, 'product.field("gtin\\") = 1 --") = "4001"')) == []


def test_a_slow_query_is_stopped(conn):
    with pytest.raises(PrismError) as err:
        fc.run(conn, "WITH RECURSIVE c(x) AS (SELECT 1 UNION ALL SELECT x + 1 FROM c) SELECT count(*) FROM c", [],
               limit=0.05)
    assert err.value.code == "filter_timeout"


def test_the_field_list_describes_every_field():
    listed = {f["name"]: f for f in fields_module.describe(filter_fields.product_context(PID))}
    assert {"family", "status", "inputs.any", "result", "portfolio.descendant_of", "product.volume"} <= set(listed)
    assert listed["inputs.any"]["choices"] == {"scope": ["boundary", "reference"]}
    assert listed["status"]["values"][0] == "no_model"
