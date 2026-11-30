"""What a member of one of the report's lists is called in a message to a person or an agent.

A member is *identified* by the fields of its list (`report_bindings.RANKED_LISTS`) and *called* by a
name. For most lists the two coincide: a group's key, a flow's name. A variant is the exception — its
identity is one opaque key — and a message built from the identity alone reads "now led by
variant=312e… · 58f3…, not variant=312e… · a2ad…", two keys nobody can read. This module finds the
name: in the identity where it carries one, else on the member that has this identity in today's list.
"""
from __future__ import annotations

from typing import Any

from prism_lca.engine import report_data as rd


def called(head: str, identity: dict[str, Any], data: dict[str, Any], bindings: dict[str, dict[str, Any]] | None) -> str:
    """The member of the list at `head` with this `identity`, by the name the page prints for it.

    A member that has left the list has no name left to give: it keeps its identity, spelled out.
    """
    if any(str(identity.get(field) or "").strip() for field in rd.MEMBER_LABEL_FIELDS):
        return rd.member_label(identity)
    field = rd.IDENTITY_LABELS.get(rd.registry_key(head))
    items = rd.bound_lookup(head, data, bindings) if field and identity else None
    for item in items if isinstance(items, list) else []:
        if isinstance(item, dict) and rd.identity_matches(item, identity) and str(item.get(field) or "").strip():
            return str(item[field]).strip()
    return rd.member_label(identity)


__all__ = ["called"]
