"""What each of several parameters does to one indicator across its own range, in one run.

A reader with an assumed range per parameter needs, for each of them, the score at a few values against the score
the model has. Asked as one curve per parameter, every question takes its turn at the LCA lock and prepares the
model again, which is nearly all of its cost (a step is about a millisecond); with several models being worked on
at once, a dozen questions then wait for minutes. Here the model is prepared once.

The ranges are independent questions: one that cannot be answered (a value the parameter's rule refuses, a formula
that fails there) carries its reason, and the others are answered.
"""
from __future__ import annotations

from peewee import PeeweeException

from prism_lca.engine import lca_generation, lca_inputs, method_lookup, param_rules
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.sensitivity import _broken, _rules, _Session, _unit
from prism_lca.errors import PrismError


def ranges(database: str, code: str, method, asked: list[tuple[str, list[float]]], amount: float = 1.0) -> dict:
    """The baseline score, and per entry of ``asked`` (parameter, values) the scores with that parameter alone at
    each value: ``{"param", "origin", "values", "scores"}``, with ``breaks`` where a value breaks another
    parameter's rule, or ``{"param", "error"}``."""
    m = method_lookup.resolve_method(method)
    out: list[dict] = []
    first: tuple[float, tuple] | None = None
    while first is None or len(out) < len(asked):
        with _Session(database, code, [m], amount, "ranges of parameters") as run:
            rules = _rules(database)
            run.begin()
            base, start = run.scores({})
            state = (str(get_bd().projects.current), lca_generation.model_stamp(lca_inputs.hull({database})))
            first = first or (base[0], state)
            if state != first[1]:
                raise PrismError("The model changed while the ranges were calculated.", code="model_changed",
                                 hint="Ask again: the ranges have to be measured on one state of the model.")
            for param, values in asked[len(out):]:
                answer, failed = _one(run, rules, param, [float(v) for v in values], start)
                out.append(answer)
                if failed and run.fast is None:
                    break  # a step half written: leaving the run puts the model back, the rest starts from there
    return {"method": list(m), "unit": _unit(m), "score": first[0], "ranges": out}


def _one(run: _Session, rules: dict[str, dict], param: str, values: list[float],
         start: dict[str, float]) -> tuple[dict, bool]:
    """The entry of one range, and whether a step of it failed while it was being calculated."""
    if param not in run.base_vals:
        return {"param": param, "error": "The model has no parameter of this name."}, False
    rule = rules.get(param) or {}
    if any(param_rules.violates(rule, v) for v in values):
        return {"param": param, "error": f"Not allowed: it must be {param_rules.describe(rule)}."}, False
    scores, breaks = [], []
    try:
        for v in values:
            step, now = run.scores({param: v})
            scores.append(step[0])
            breaks += [{"at": v, **b} for b in _broken(rules, param, now)]
    except (OSError, PeeweeException):  # the disk or the database, not this range
        raise
    except Exception as exc:  # noqa: BLE001 - a written step raises whatever the formula does (a division by zero)
        if getattr(exc, "code", None) == "param_window_marker_failed":
            raise
        reason = exc.message if isinstance(exc, PrismError) else f"{type(exc).__name__}: {exc}"
        return {"param": param, "error": reason}, True
    return {"param": param, "origin": start[param], "values": values, "scores": scores,
            **({"breaks": breaks} if breaks else {})}, False
