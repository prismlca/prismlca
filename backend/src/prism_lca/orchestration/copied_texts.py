"""What a follower's copied model still says word for word as the model it was copied from.

A copy brings its original's texts along: comments, parameter notes, the study's free text. A worker adapts the
values and rewrites the texts of what it touches; a sentence it never touched goes on speaking about the other
product (its pack, an ingredient), and nothing else tells such a sentence from one that holds for both. This reads
them out for the worker to judge before its first review.

Compared sentence by sentence, not text by text: a comment with a new figure in it can keep an old sentence beside
it. A sentence counts wherever the original has it, since a rebuilt process carries its texts to a new place. Left
out: the marked blocks of assumptions, which the gate has the worker check one by one, and the study fields the run's
profile sets, which are the same in every model of it. One the profile leaves empty came with the copy.
"""
from __future__ import annotations

import json
import re
from collections.abc import Iterator
from typing import Any

from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.params import list_params
from prism_lca.engine.study import StudyMetaStore
from prism_lca.orchestration import store

_SENTENCE = re.compile(r"(?<=[.;!?])\s+|\n+")
_BLOCK = re.compile(r"^\s*\[A-[0-9a-f]{6}\].*$", re.MULTILINE)
#: Shorter pieces ("n/a", "ok.") say nothing about a product.
MIN_LENGTH = 6
STUDY_FIELDS = ("goal", "scope", "functional_unit", "geography", "system_boundaries", "cutoff_criteria", "allocation",
                "system_allocation", "notes")


def sentences(text: Any) -> list[str]:
    """The sentences of ``text`` without its assumption blocks, in order, each once."""
    if not isinstance(text, str):
        return []
    parts = (" ".join(p.split()) for p in _SENTENCE.split(_BLOCK.sub("", text)))
    return list(dict.fromkeys(p for p in parts if len(p) >= MIN_LENGTH))


def _texts(database: str) -> Iterator[tuple[dict, Any]]:
    """Every text of a model with the place it stands in."""
    for act in get_bd().Database(database):
        process = str(act.get("name") or act.key[1])
        yield {"kind": "process", "name": process, "code": act.key[1]}, act.get("comment")
        for ex in act.exchanges():
            if comment := ex.get("comment"):
                name = "its product" if ex.get("type") == "production" else str(ex.get("name") or ex.input.get("name"))
                yield {"kind": "exchange", "name": name, "process": process, "code": act.key[1],
                       "exchange": ex.get("prism_uid")}, comment
    for p in list_params(database):
        yield {"kind": "parameter", "name": p["name"]}, p.get("description")
    study = StudyMetaStore().get(database)
    for field in STUDY_FIELDS:
        yield {"kind": "study", "name": field}, study.get(field)
    for item in study.get("limitations") or []:
        yield {"kind": "study", "name": "limitations"}, item.get("text")


def _set_by_profile(profile: dict) -> set[str]:
    """The study fields a new model's study gets from the profile (the run's ``studyPrefill``): those it states."""
    unit = profile.get("functional_unit") or {}
    stated = {"goal": profile.get("purpose"), "functional_unit": unit.get("primary") or unit.get("secondary"),
              "system_boundaries": profile.get("boundary"), "geography": profile.get("country_of_sale")}
    return {field for field, value in stated.items() if str(value or "").strip()}


def unchanged(database: str, original: str, profile: dict) -> list[dict]:
    """The places of ``database`` that hold sentences of ``original``, each with those sentences."""
    given = _set_by_profile(profile)
    known = {s for _, text in _texts(original) for s in sentences(text)}
    out = []
    for place, text in _texts(database):
        if place["kind"] == "study" and place["name"] in given:
            continue
        if kept := [s for s in sentences(text) if s in known]:
            out.append({**place, "sentences": kept})
    return out


def of_task(task_id: str) -> dict:
    """``{"original": name | None, "texts": [...]}`` for the task's model; nothing for a model that did not start as
    a copy, or whose original is gone."""
    none = {"original": None, "texts": []}
    with store.reading() as conn:
        if conn is None:
            return none
        row = conn.execute(
            "SELECT t.plan, b.database, pr.body AS profile FROM task t JOIN binding b ON b.id = t.binding_id "
            "JOIN run r ON r.id = t.run_id JOIN profile_revision pr ON pr.id = r.profile_revision_id WHERE t.id = ?",
            (task_id,)
        ).fetchone()
        start = (json.loads(row["plan"]) if row and row["plan"] else {}).get("start") or {}
        source = None
        if start.get("strategy") == "copy":
            # By its binding, so a renamed original is found and another model under its old name is not.
            source = conn.execute("SELECT database FROM binding WHERE id = ? AND state != 'deleted'",
                                  (start["precedent"]["binding_id"],)).fetchone()
    known = get_bd().databases
    if source is None or source["database"] not in known or row["database"] not in known:
        return none
    return {"original": source["database"],
            "texts": unchanged(row["database"], source["database"], json.loads(row["profile"] or "{}"))}
