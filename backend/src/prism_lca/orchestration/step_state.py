"""What one journaled step of a work order finds in its model right now: the value the dry run read (``before``),
the value it is to set (``after``), or neither (``other``).

The main process asks this just before it writes a step and writes only on ``before``; ``after`` is a step that
already happened (a write whose answer was lost, an interrupted run taken up again) and ``other`` is a conflict a
person looks at. Read from the model itself, never from the model index, which may lag behind a write a moment
ago. Nothing here writes.
"""
from __future__ import annotations

from typing import Any

from prism_lca.engine.bootstrap import get_bd


def _same(a: Any, b: Any) -> bool:
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return abs(float(a) - float(b)) <= 1e-12 * max(1.0, abs(float(a)), abs(float(b)))
    return a == b


def _exchange(model: str, process: str, uid: str) -> Any | None:
    try:
        act = get_bd().get_activity((model, process))
    except Exception:  # noqa: BLE001 - a process deleted meanwhile is simply not there
        return None
    for ex in act.exchanges():
        if ex.get("prism_uid") == uid:
            return ex
    return None


def _value(ex: Any) -> dict:
    return {"amount": ex.get("amount"), "formula": ex.get("formula") or None}


def _now(model: str, op: dict) -> Any:
    """The current value of what the step addresses, in the shape of its before/after (``None``: not there)."""
    kind = op["kind"]
    if kind in ("replace_supplier", "set_amount", "set_formula"):
        ex = _exchange(model, op["process"], op["uid"])
        if ex is None:
            return None
        return {"input": list(ex.input.key)} if kind == "replace_supplier" else _value(ex)
    if kind == "set_parameter":
        from prism_lca.engine import params

        for p in params.list_params(model):
            if p["name"] == op["name"]:
                return {"amount": p.get("amount"), "formula": p.get("formula") or None}
        return None
    if kind == "add_tag":
        from prism_lca.engine.tags import TagStore

        store_ = TagStore()
        items = store_.model_items(model).get(f"{model}/{op['process']}") or []
        want = (op["after"]["dimension"].casefold(), op["after"]["value"].casefold())
        return {"present": any((str(t.get("dimension") or "").casefold(), str(t.get("value") or "").casefold()) == want
                               for t in items)}
    if kind == "set_study_field":
        from prism_lca.engine.study import StudyMetaStore

        return {"value": (StudyMetaStore().get(model) or {}).get(op["field"]) or ""}
    raise ValueError(f"unknown step kind {kind}")


def _holds(kind: str, now: Any, want: Any, *, after: bool) -> bool:
    if now is None:
        return False
    if kind == "add_tag":
        return now["present"] is after
    if kind in ("set_amount", "set_formula", "set_parameter"):
        # A value driven by a formula is the formula: its amount follows whatever an earlier step changed.
        if want.get("formula"):
            return now["formula"] == want["formula"]
        return not now["formula"] and _same(now["amount"], want.get("amount"))
    return all(_same(now.get(k), v) for k, v in want.items())


def state(model: str, op: dict) -> dict:
    """``{"state": "before" | "after" | "other", "now": value}`` of one step on its model."""
    now = _now(model, op)
    if _holds(op["kind"], now, op["after"], after=True):
        return {"state": "after", "now": now}
    if _holds(op["kind"], now, op["before"], after=False):
        return {"state": "before", "now": now}
    return {"state": "other", "now": now}
