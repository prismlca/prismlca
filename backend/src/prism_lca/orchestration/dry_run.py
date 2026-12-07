"""A plan turned into the exact operations it would carry out on one model — without writing anything.

Responsible for the materialization a work order's dry run shows and its run later carries out: for each step,
which inputs, parameters, processes or study fields of this model it acts on, what each holds now (the state a
write will expect) and the **absolute** value it is to hold afterwards — a factor becomes the value it gives, a
formula times a factor becomes the formula text ``(<old>) * f``, a supplier given by name becomes the one dataset
it names here. The run never computes anything again; it compares and writes these values.

The steps are simulated **in order** on a working copy of the model's index rows, so a later step sees what an
earlier one changed (a supplier replaced first, its amount set second).

**Never a change for want of evidence.** An input whose matching attribute is unknown (no CPC code, no name) is
left alone and said so; a process for which an exception holds or stays unknown is left alone. A supplier that is
not exactly one dataset, or one in another unit, makes the target *ambiguous*: a person chooses, or hands it to
the AI worker.

Reads the model index (fresh, see model_index/index.py), the model's parameters and study, and the datasets a
supplier is looked up among. Nothing here writes.
"""
from __future__ import annotations

import sqlite3
from typing import Any

from prism_lca.engine.activity_classes import classify_activity
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.guardrails import is_read_only
from prism_lca.orchestration import work_plan as wp
from prism_lca.orchestration.model_index.fields import process_context
from prism_lca.orchestration.model_index.filter import compile as fc
from prism_lca.orchestration.model_index.materials import material_of

#: How many candidate datasets an ambiguous supplier offers to choose from.
MAX_OPTIONS = 8


def _factor(f: float | None) -> str:
    """A factor as it reads in a formula: 2, not 2.0."""
    f = float(f or 1.0)
    return repr(int(f)) if f.is_integer() and abs(f) < 1e15 else repr(f)


def _fold(value: Any) -> str | None:
    return None if value is None else str(value).casefold()


def _match(row: dict, m: wp.Match) -> bool | None:
    """True / False / None (unknown): whether an input row meets every condition of ``m``."""
    checks: list[bool | None] = []
    if m.scope == "reference":
        checks.append(bool(row["is_reference"]))
    elif m.scope == "boundary":
        checks.append(bool(row["boundary"]))
    name = _fold(row["input_name"])
    if m.name:
        checks.append(None if name is None else name == m.name.casefold())
    if m.name_contains:
        checks.append(None if name is None else m.name_contains.casefold() in name)
    if m.location != "*":
        loc = _fold(row["input_location"])
        checks.append(None if loc is None else loc == m.location.casefold())
    if m.input_database:
        checks.append(row["input_db"] == m.input_database)
    if m.input_code:
        checks.append(row["input_code"] == m.input_code)
    if m.cpc:
        checks.append(None if not row["cpc"] else str(row["cpc"]).startswith(m.cpc))
    if m.material:
        checks.append(None if row["material"] is None else row["material"] == m.material.casefold())
    if any(c is False for c in checks):
        return False
    return None if any(c is None for c in checks) else True


def _dataset(key: tuple[str, str]) -> dict | None:
    get_bd()
    from bw2data.backends import ActivityDataset as AD

    r = AD.select(AD.data).where((AD.database == key[0]) & (AD.code == key[1])).tuples().first()
    return (r[0] or {}) if r else None


def _option(db: str, code: str, data: dict) -> dict:
    return {"database": db, "code": code, "name": data.get("name"), "location": data.get("location"),
            "product": data.get("reference product"), "unit": data.get("unit")}


def _candidates(db: str, name: str, location: str | None, product: str | None) -> list[dict]:
    get_bd()
    from bw2data.backends import ActivityDataset as AD

    query = AD.select(AD.code, AD.data).where((AD.database == db) & (AD.name == name))
    if location is not None:
        query = query.where(AD.location == location)
    if product:
        query = query.where(AD.product == product)
    return [_option(db, code, data or {}) for code, data in query.limit(MAX_OPTIONS + 1).tuples()]


class _Model:
    """The working copy of one model a plan is simulated on."""

    def __init__(self, conn: sqlite3.Connection, model: str, background: str | None) -> None:
        self.model = model
        self.background = background or None
        self.inputs = [dict(r) for r in conn.execute(
            "SELECT * FROM idx_input WHERE model = ? ORDER BY process_code, uid", (model,))]
        self.processes = [r[0] for r in conn.execute("SELECT code FROM idx_process WHERE model = ? ORDER BY code",
                                                      (model,))]
        ref = conn.execute("SELECT reference_code FROM idx_model WHERE model = ?", (model,)).fetchone()
        self.reference = ref[0] if ref else None
        self.tags = {(r[0], _fold(r[1]), _fold(r[2])) for r in conn.execute(
            "SELECT process_code, dimension, value FROM idx_tag WHERE model = ?", (model,))}
        from prism_lca.engine import params
        from prism_lca.engine.study import StudyMetaStore

        self.params = {p["name"]: {"amount": p.get("amount"), "formula": p.get("formula") or None}
                       for p in params.list_params(model)}
        self.study = StudyMetaStore().get(model) or {}


def excluded_processes(conn: sqlite3.Connection, model: str, exceptions: list[str]) -> tuple[set[str], list[str]]:
    """The processes every step leaves alone: those an exception holds for, or stays unknown for."""
    out: set[str] = set()
    notes: list[str] = []
    for text in exceptions:
        res = fc.evaluate(conn, process_context(model), text)
        out |= set(res["ids"]) | {u["id"] for u in res["unknown"]}
        if res["unknown"]:
            notes.append(f"{len(res['unknown'])} process(es) left alone because it is unknown whether "
                         f"'{text}' holds for them")
    return out, notes


def choice_key(step: int, process: str, uid: str) -> str:
    """The key a person's choice for one ambiguous input is kept under: the step it answers, then the input. A
    later step that replaces the same input again is not answered by it."""
    return f"{step}/{process}/{uid}"


def _resolve(m: _Model, row: dict, s: wp.Supplier, pinned: dict | None) -> dict:
    """The supplier for one input: {"key", "data"} | {"none": why} | {"ambiguous": why, "options": [...]}.
    ``pinned`` is the dataset a person chose for this input at this step."""
    current = _dataset((row["input_db"], row["input_code"])) or {}
    if pinned:
        key = (pinned["database"], pinned["code"])
        data = _dataset(key)
        if data is None:
            return {"none": f"the chosen dataset {key[0]}/{key[1]} does not exist"}
    elif s.database and s.code:
        key = (s.database, s.code)
        data = _dataset(key)
        if data is None:
            return {"none": f"the dataset {key[0]}/{key[1]} does not exist"}
    else:
        db = row["input_db"] if is_read_only(row["input_db"]) else m.background
        if not db:
            return {"none": "no background to look the supplier up in (set one in the profile)"}
        location = None if s.location == "*" else row["input_location"] if s.location == "same" else s.location
        found = _candidates(db, s.name or "", location, s.reference_product)
        if not found:
            return {"none": f"no dataset named '{s.name}' in {location or 'any location'} in {db}"}
        if len(found) > 1:
            return {"ambiguous": f"{len(found) if len(found) <= MAX_OPTIONS else 'more than ' + str(MAX_OPTIONS)} "
                                 f"datasets are named '{s.name}' in {location or 'any location'}",
                    "options": found[:MAX_OPTIONS]}
        key = (found[0]["database"], found[0]["code"])
        data = _dataset(key) or {}
    if (data.get("unit") or "") != (current.get("unit") or ""):
        return {"ambiguous": f"'{data.get('name')}' is in {data.get('unit')!r}, the input in {current.get('unit')!r}",
                "options": []}
    return {"key": key, "data": data}


class _Steps:
    """The simulation of one plan on one model: the operations found so far, and what was ambiguous."""

    def __init__(self, m: _Model, left_alone: set[str], forced: dict | None) -> None:
        self.m = m
        self.left_alone = left_alone
        self.forced = forced
        self.ops: list[dict] = []
        self.ambiguous: list[dict] = []

    def op(self, step: int, kind: str, before: Any, after: Any, **where: Any) -> None:
        self.ops.append({"seq": len(self.ops), "step": step, "kind": kind, "before": before, "after": after, **where})

    # -- inputs -----------------------------------------------------------------------------------------
    def inputs(self, n: int, step: wp.ReplaceSupplier | wp.SetAmount, found: dict) -> None:
        for row in self.m.inputs:
            hit = _match(row, step.match)
            if hit is False:
                continue
            if row["process_code"] in self.left_alone:
                found["left_alone"] += 1
                continue
            if hit is None:
                found["unknown"] += 1
                continue
            found["matched"] += 1
            where = {"process": row["process_code"], "uid": row["uid"], "label": row["input_name"]}
            if not row["uid"]:
                self.ambiguous.append({"step": n, **where, "why": "the input has no uid and cannot be addressed"})
            elif isinstance(step, wp.ReplaceSupplier):
                self._supplier(n, step, row, where, found)
            else:
                self._amount(n, step, row, where, found)

    def _supplier(self, n: int, step: wp.ReplaceSupplier, row: dict, where: dict, found: dict) -> None:
        got = _resolve(self.m, row, step.replace_with,
                       (self.forced or {}).get(choice_key(n, row["process_code"], row["uid"])))
        if "none" in got:
            found.setdefault("not_found", []).append(got["none"])
            return
        if "ambiguous" in got:
            self.ambiguous.append({"step": n, **where, "why": got["ambiguous"], "options": got["options"]})
            return
        key = list(got["key"])
        if key == [row["input_db"], row["input_code"]]:
            found["already"] += 1
            return
        data = got["data"]
        self.op(n, "replace_supplier", {"input": [row["input_db"], row["input_code"]]}, {"input": key}, **where,
                to=data.get("name"))
        cpc = classify_activity(data)[1] or None
        row.update(input_db=key[0], input_code=key[1], input_name=data.get("name"), input_location=data.get("location"),
                   cpc=cpc, material=material_of(cpc), boundary=int(key[0] != self.m.model))

    def _amount(self, n: int, step: wp.SetAmount, row: dict, where: dict, found: dict) -> None:
        before = {"amount": row["amount"], "formula": row["formula"]}
        if step.formula is not None or (step.factor is not None and row["formula"]):
            formula = step.formula if step.formula is not None else f"({row['formula']}) * {_factor(step.factor)}"
            if formula == row["formula"]:
                found["already"] += 1
                return
            self.op(n, "set_formula", before, {"formula": formula}, **where)
            row["formula"] = formula
            return
        amount = step.amount if step.amount is not None else (row["amount"] or 0.0) * (step.factor or 1.0)
        if amount == row["amount"] and not row["formula"]:
            found["already"] += 1
            return
        self.op(n, "set_amount", before, {"amount": amount}, **where)
        row.update(amount=amount, formula=None)

    # -- the rest ---------------------------------------------------------------------------------------
    def parameter(self, n: int, step: wp.SetParameter, found: dict) -> None:
        p = self.m.params.get(step.name)
        if p is None:
            found["not_found"] = [f"the model has no parameter '{step.name}'"]
            return
        found["matched"] = 1
        if step.formula is not None or (step.factor is not None and p["formula"]):
            after: dict = {"formula": step.formula if step.formula is not None else f"({p['formula']}) * {_factor(step.factor)}"}
            same = after["formula"] == p["formula"]
        else:
            after = {"amount": step.amount if step.amount is not None else (p["amount"] or 0.0) * (step.factor or 1.0)}
            same = not p["formula"] and after["amount"] == p["amount"]
        if same:
            found["already"] = 1
            return
        self.op(n, "set_parameter", dict(p), after, name=step.name)
        self.m.params[step.name] = {"amount": after.get("amount"), "formula": after.get("formula")}

    def tag(self, n: int, step: wp.AddTag, found: dict) -> None:
        codes = [c for c in ([self.m.reference] if step.process == "reference" else self.m.processes) if c]
        if not codes:
            found["not_found"] = ["the model has no reference process"]
        for code in codes:
            if code in self.left_alone:
                found["left_alone"] += 1
                continue
            found["matched"] += 1
            tag = (code, step.dimension.casefold(), step.value.casefold())
            if tag in self.m.tags:
                found["already"] += 1
                continue
            self.op(n, "add_tag", None, {"dimension": step.dimension, "value": step.value}, process=code)
            self.m.tags.add(tag)

    def study(self, n: int, step: wp.SetStudyField, found: dict) -> None:
        found["matched"] = 1
        now = self.m.study.get(step.field) or ""
        if now == step.value:
            found["already"] = 1
            return
        self.op(n, "set_study_field", {"value": now}, {"value": step.value}, field=step.field)
        self.m.study[step.field] = step.value


def materialize(conn: sqlite3.Connection, model: str, plan: wp.Plan, *, background: str | None = None,
                forced: dict | None = None) -> dict:
    """``{"verdict", "ops", "detail", "question"}`` for one model; the caller has refreshed its index.

    ``forced`` maps :func:`choice_key` to a supplier a person chose for an input that was ambiguous at that step."""
    m = _Model(conn, model, background)
    left_alone, notes = excluded_processes(conn, model, plan.exceptions)
    run = _Steps(m, left_alone, forced)
    detail: list[dict] = [{"note": n} for n in notes]
    matched = False
    for n, step in enumerate(plan.steps):
        found = {"step": n, "kind": step.kind, "matched": 0, "already": 0, "unknown": 0, "left_alone": 0}
        if isinstance(step, (wp.ReplaceSupplier, wp.SetAmount)):
            run.inputs(n, step, found)
        elif isinstance(step, wp.SetParameter):
            run.parameter(n, step, found)
        elif isinstance(step, wp.AddTag):
            run.tag(n, step, found)
        else:
            run.study(n, step, found)
        matched = matched or found["matched"] > 0
        detail.append(found)
    if run.ambiguous:
        options = [o for a in run.ambiguous for o in a.get("options", [])]
        return {"verdict": "ambiguous", "ops": run.ops, "detail": detail,
                "question": {"inputs": run.ambiguous, "options": options[:MAX_OPTIONS] if len(run.ambiguous) == 1
                             else []}}
    verdict = "no_match" if not matched else ("would_change" if run.ops else "unchanged")
    return {"verdict": verdict, "ops": run.ops, "detail": detail, "question": None}
