"""A work order's plan: typed steps a dry run turns into exact operations per model.

A plan says what should change in every target model, in terms that hold across models — "replace the boundary
input named X with the dataset in the same location", "multiply the parameter transport_km by 1.2" — never in
row ids. Each step is validated here before anything reads a model, and every refusal is a sentence that says
how to write the step instead: plans are written by people in a form and proposed by a model from a sentence,
and both read the refusal.

Steps:

* ``replace_supplier`` — inputs that ``match`` are pointed at another dataset (``replace_with``), keeping their
  amount, formula and tags;
* ``set_amount`` — inputs that ``match`` get an amount, a formula, or their amount (or formula) times a factor;
* ``set_parameter`` — a parameter of the model gets an amount, a formula, or its value times a factor;
* ``add_tag`` — the reference process, or every process, gets a tag;
* ``set_study_field`` — a field of the model's study gets a text.

``exceptions`` are filters over a model's processes (model_index/fields.py ``process_context``): a process that
meets one — **or for which it stays unknown** — is left alone by every step. Missing evidence is never permission.
"""
from __future__ import annotations

import json
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from prism_lca.errors import PrismError

#: The study fields a plan may set: free texts of the study form (engine/study.py ``FIELDS``).
STUDY_FIELDS = ("goal", "scope", "functional_unit", "geography", "reference_year", "system_boundaries",
                "cutoff_criteria", "allocation", "notes")
MAX_STEPS = 20
MAX_EXCEPTIONS = 10


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Match(_Strict):
    """Which inputs of a model a step acts on. Every condition given must hold; text is compared ignoring case."""

    scope: Literal["reference", "boundary", "all"] = "boundary"
    name: str | None = None
    name_contains: str | None = None
    location: str = "*"
    input_database: str | None = None
    input_code: str | None = None
    cpc: str | None = None
    material: str | None = None

    @model_validator(mode="after")
    def _something(self) -> Match:
        if not any((self.name, self.name_contains, self.input_code, self.cpc, self.material)):
            raise ValueError("match needs at least one of name, name_contains, input_code, cpc or material — "
                             "scope and location alone would match every input")
        return self


class Supplier(_Strict):
    """The dataset an input is pointed at: by its key, or by name and location in the input's own database (or
    the profile's background). ``location = "same"`` keeps each input's own location, ``"*"`` takes any (several
    datasets then make the target ambiguous)."""

    database: str | None = None
    code: str | None = None
    name: str | None = None
    location: str = "same"
    reference_product: str | None = None

    @model_validator(mode="after")
    def _one_way(self) -> Supplier:
        by_key = bool(self.database and self.code)
        if by_key == bool(self.name):
            raise ValueError("replace_with is either {database, code} or {name, location[, reference_product]}")
        return self


class _Value(_Strict):
    amount: float | None = None
    formula: str | None = None
    factor: float | None = None

    @model_validator(mode="after")
    def _exactly_one(self) -> _Value:
        given = [k for k in ("amount", "formula", "factor") if getattr(self, k) is not None]
        if len(given) != 1:
            raise ValueError("give exactly one of amount, formula or factor")
        if self.factor is not None and not (self.factor > 0):
            raise ValueError("factor must be greater than 0")
        if self.formula is not None and not self.formula.strip():
            raise ValueError("formula is empty")
        return self


class ReplaceSupplier(_Strict):
    kind: Literal["replace_supplier"]
    match: Match
    replace_with: Supplier


class SetAmount(_Value):
    kind: Literal["set_amount"]
    match: Match


class SetParameter(_Value):
    kind: Literal["set_parameter"]
    name: str = Field(min_length=1)


class AddTag(_Strict):
    kind: Literal["add_tag"]
    process: Literal["reference", "all"] = "reference"
    dimension: str = Field(min_length=1)
    value: str = Field(min_length=1)


class SetStudyField(_Strict):
    kind: Literal["set_study_field"]
    field: Literal["goal", "scope", "functional_unit", "geography", "reference_year", "system_boundaries",
                   "cutoff_criteria", "allocation", "notes"]
    value: str


Step = Annotated[ReplaceSupplier | SetAmount | SetParameter | AddTag | SetStudyField, Field(discriminator="kind")]


class Plan(_Strict):
    steps: list[Step] = Field(min_length=1, max_length=MAX_STEPS)
    exceptions: list[str] = Field(default_factory=list, max_length=MAX_EXCEPTIONS)


def _where(loc: tuple) -> str:
    parts = [str(p) for p in loc if p not in ("steps",)]
    out = []
    for p in parts:
        out.append(f"step {int(p) + 1}" if p.isdigit() and not out else p)
    return " › ".join(out) or "the plan"


def parse(data: Any) -> Plan:
    """The plan, validated; a refusal names the step and the field."""
    try:
        plan = Plan.model_validate(data)
    except ValidationError as exc:
        first = exc.errors()[0]
        message = str(first.get("msg", "")).removeprefix("Value error, ")
        raise PrismError(f"The plan is not valid at {_where(tuple(first.get('loc', ())))}: {message}.",
                         code="plan_invalid", status_code=400,
                         hint="Steps are replace_supplier, set_amount, set_parameter, add_tag and set_study_field; "
                              "the form shows the fields each one takes.") from exc
    from prism_lca.orchestration.model_index.fields import process_context
    from prism_lca.orchestration.model_index.filter.compile import compile_filter

    # Compiled, not only parsed: a field the process context lacks is refused with the plan, not at the dry run.
    for i, text in enumerate(plan.exceptions):
        try:
            compile_filter(text, process_context(""))
        except PrismError as exc:
            fields = ", ".join(sorted(process_context("").fields))
            raise PrismError(f"Exception {i + 1} is not a valid filter: {exc} An exception filters the model's "
                             f"processes, with the fields {fields}.", code="plan_invalid",
                             status_code=400) from exc
    return plan


def canonical(plan: Plan) -> str:
    """One text per plan, for telling whether a dry run was made for the plan as it is."""
    return json.dumps(plan.model_dump(mode="json", exclude_none=True), sort_keys=True, separators=(",", ":"))


def schema() -> dict:
    """The JSON schema of a plan, for the form and for a model proposing one."""
    return Plan.model_json_schema()
