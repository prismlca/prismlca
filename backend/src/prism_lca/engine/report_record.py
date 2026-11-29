"""What a chapter records about its wording: who wrote it, who changed it last, how it was accepted.

Three questions about a chapter used to be answered by one field each borrowed from the other:

* **Who wrote it** decides whether the author has to release it (`needs_release`). It was derived from
  whether the last write named a model — so a repair the author carried out with one click, which
  names none, turned a model's chapter into a hand-written one that needed no release.
* **Under which rule its wording was accepted** decides how the chapter is judged later
  (`report_gate.gate_block`, a repair of a typed number): by every check, or by the contract alone
  because somebody else answers for the language. It was derived from "is there a review record".
* **Whether a second reader read it** is a fact about that record (`report_review.reading`). The same
  record also holds the typed numbers kept for the author, so a chapter nobody had read counted as read
  the moment it carried one.

Here they are three stored facts, and a fourth beside them: who made the wording the chapter has now,
which is what the list of earlier wordings names each entry by (`report_revisions`).

    source, model, client, generated_at   who wrote the chapter                    ORIGIN_FIELDS
    changed   {by, name, at}              who made the present wording             `changed`
    accepted  {rule, by, text_version, at} how the present wording was accepted    `accepted`

`accepted` describes one wording and is read only while the chapter still has it (`acceptance`); a
hand edit goes through no gate, so the store drops the record with the text it described.
"""
from __future__ import annotations

from typing import Any

from prism_lca.engine._store import now_iso

#: Every finding outside the advisory set blocked — the gate on its own.
GATE = "gate"
#: A second model read the text; only the contract blocked (`report_review.CONTRACT_FINDINGS`).
CONTRACT_READ = "contract_read"
#: Nobody read the text and only the contract blocked: whoever wrote it answers for the language.
CONTRACT_UNREAD = "contract_unread"
RULES = (GATE, CONTRACT_READ, CONTRACT_UNREAD)

#: Who can make a wording: the author in the app, a model the app called, a client from outside.
AUTHOR, MODEL, CLIENT = "author", "model", "client"
MAKERS = (AUTHOR, MODEL, CLIENT)

#: The stored fields that say who wrote the chapter. `client` names an external client that wrote or
#: changed it from outside the app; a chapter with one is somebody else's text like a model's.
ORIGIN_FIELDS = ("source", "model", "client", "generated_at")


def needs_release(section: dict[str, Any]) -> bool:
    """Whether the author has to release this chapter: somebody other than the author wrote it."""
    return bool(section.get("model") or section.get("client") or section.get("source") == "ai")


def origin_fields(section: dict[str, Any]) -> dict[str, Any]:
    """The chapter's origin as it is stored — what an earlier wording takes along and brings back."""
    return {key: section.get(key) for key in ORIGIN_FIELDS}


def written(model: str | None) -> dict[str, Any]:
    """The origin of a chapter written through the gate just now: by this model, or without one."""
    return {"source": "ai" if model else "user", "model": model, "client": None, "generated_at": now_iso()}


def changed(by: str, name: str | None = None) -> dict[str, Any]:
    """Who made the wording being stored — stamped with every text write that knows."""
    return {"by": by, "name": name, "at": now_iso()}


def accepted(rule: str, by: str | None, text: str) -> dict[str, Any]:
    """The acceptance of `text`: the rule that decided, and who answered for what the rule left out —
    the reading model under `CONTRACT_READ`, the client under `CONTRACT_UNREAD`, nobody under `GATE`."""
    from prism_lca.engine.report_store import text_version

    return {"rule": rule, "by": by, "text_version": text_version(text), "at": now_iso()}


def acceptance(section: dict[str, Any]) -> dict[str, Any] | None:
    """The chapter's acceptance record, while it still describes the text the chapter has."""
    from prism_lca.engine.report_store import text_version

    record = section.get("accepted")
    if (
        isinstance(record, dict)
        and record.get("rule") in RULES
        and record.get("text_version") == text_version(section.get("text"))
    ):
        return record
    return None


def rule(section: dict[str, Any]) -> str:
    """The rule the chapter's present wording was accepted under.

    A chapter stored before the record existed has none: a reading that still describes its text means
    the contract decided, anything else that the gate did. A wording nobody accepted — a hand edit —
    is judged by the gate too, which is the rule that asks nothing of anyone else.
    """
    from prism_lca.engine import report_review

    record = acceptance(section)
    if record is not None:
        return str(record["rule"])
    return CONTRACT_READ if report_review.reading(section) else GATE


def contract_decides(section: dict[str, Any]) -> bool:
    """Whether only the contract judges this chapter as it stands — the word readings are not the
    gate's to raise again once a reader, or the client that wrote it, has answered for them."""
    return rule(section) != GATE


def accepted_by(section: dict[str, Any]) -> str | None:
    """Who answered for the present wording under its rule — carried over by a repair."""
    from prism_lca.engine import report_review

    record = acceptance(section)
    if record is not None:
        return record.get("by")
    return (report_review.reading(section) or {}).get("reviewer")


def clean(section: dict[str, Any]) -> dict[str, Any]:
    """The record fields of a chapter read from outside the store (a bundle), each kept only in the
    shape this module writes — a foreign value must not decide a release or a rule."""
    out: dict[str, Any] = {}
    record = section.get("accepted")
    if isinstance(record, dict) and record.get("rule") in RULES and isinstance(record.get("text_version"), str):
        out["accepted"] = {
            "rule": record["rule"],
            "by": _text(record.get("by")),
            "text_version": record["text_version"],
            "at": _text(record.get("at")),
        }
    maker = section.get("changed")
    if isinstance(maker, dict) and maker.get("by") in MAKERS:
        out["changed"] = {"by": maker["by"], "name": _text(maker.get("name")), "at": _text(maker.get("at"))}
    if _text(section.get("client")):
        out["client"] = _text(section.get("client"))
    return out


def _text(value: Any, limit: int = 200) -> str | None:
    return str(value)[:limit] if isinstance(value, str) and value.strip() else None
