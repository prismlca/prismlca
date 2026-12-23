"""What a profile key means in a revision written without it (orchestration/profile_format.py ``ABSENT``).

A revision is never rewritten, so one written before a key existed lacks it for good. Read as a change, such a gap
would make every model built on an older revision outdated at the next revision — even one that only raised the
budget — and saving the older revision unchanged would write a new one. So for every key of the profile, at every
depth: the table says what its absence means, saving a body without it writes that, and comparing a body without it
with one that holds it finds no change; a real change on top of a gap still counts, and a gap without an equivalent
value stays one.
"""
from __future__ import annotations

import copy
from typing import Any

import pytest

from prism_lca.orchestration import basis
from prism_lca.orchestration.profile_format import (
    ABSENT,
    NO_EQUIVALENT,
    default_body,
    filled,
    validate,
)

BACKGROUNDS = ["bg"]
MISSING = object()


def _paths(body: dict, prefix: tuple[str, ...] = ()) -> list[tuple[str, ...]]:
    out = []
    for key, value in body.items():
        out.append((*prefix, key))
        if isinstance(value, dict):
            out += _paths(value, (*prefix, key))
    return out


def _at(body: Any, path: tuple[str, ...]) -> Any:
    for key in path:
        if not isinstance(body, dict) or key not in body:
            return MISSING
        body = body[key]
    return body


def _without(body: dict, *paths: tuple[str, ...]) -> dict:
    out = copy.deepcopy(body)
    for path in paths:
        node = out
        for key in path[:-1]:
            node = node[key]
        del node[path[-1]]
    return out


def _equivalent(path: tuple[str, ...]) -> bool:
    """Whether the key has an equivalent value, and so do all of its own keys."""
    meaning = _at(ABSENT, path)
    if meaning is NO_EQUIVALENT:
        return False
    return all(_equivalent((*path, key)) for key in meaning) if isinstance(meaning, dict) else True


PATHS = _paths(default_body(BACKGROUNDS))


@pytest.mark.parametrize("path", PATHS, ids=".".join)
def test_every_profile_key_says_what_a_revision_without_it_means(path):
    shown = ".".join(path)
    assert _at(ABSENT, path) is not MISSING, (
        f"The profile key {shown} has no entry in profile_format.ABSENT. Enter what a revision written before the "
        f"key existed means: the value its readers take when it is missing (main/orchestration/briefing.ts, "
        f"reviewFrame.ts and the others), which validate must also write for a body without it — or NO_EQUIVALENT "
        f"when no value means the same. Without an entry, every model built on an older revision goes outdated at "
        f"the next revision.")
    old = _without(default_body(BACKGROUNDS), path)
    saved = validate(old, BACKGROUNDS)
    if not _equivalent(path):
        # A gap without an equivalent value stays a gap, and saving it is a change wherever a model would see it.
        assert _at(filled(old), path) is MISSING or _at(filled(old), path) != _at(saved, path)
        if path[0] not in basis.RUN_ONLY:
            assert basis.profile_changes(old, saved) == [basis.LABELS[path[0]]]
        return
    assert _at(saved, path) == _at(filled(old), path), (
        f"validate writes {_at(saved, path)!r} for a body without {shown}, but profile_format.ABSENT says such a "
        f"revision meant {_at(filled(old), path)!r}: saving an older revision unchanged would change what it says. "
        f"Make validate write what ABSENT says; an ABSENT entry never changes.")
    # Saving an older revision unchanged writes no new one, and nothing a model is built against changed.
    assert filled(old) == saved
    assert basis.profile_changes(old, saved) == []


def test_today_s_entries_stay_as_they_are():
    """What a gap meant is history: a revision written before the key existed was built on it. A new key adds an
    entry; changing one would re-read every older revision."""
    roles = {"classify": "", "pilot": "", "follower": "", "review": "", "research": ""}
    assert ABSENT == {
        "purpose": "", "background": {"database": ""}, "methods": [], "method_family": "",
        "functional_unit": {"primary": "", "secondary": ""}, "boundary": "", "stages": [], "electricity": "",
        "transport_defaults": {"distribution_km": NO_EQUIVALENT, "mode": ""}, "country_of_sale": "",
        "allowed_sources": ["product data", "knowledge base", "background database"], "web_research": False,
        "reference_research": False, "roles": roles, "concurrency": 4, "budget_usd": 0.0,
        "cost_cap_per_product_usd": {"pilot": 0.0, "follower": 0.0},
        "pilots_per_family": 2, "best_seller_by": "units", "pilot_release": "manual", "followers_start": "copy",
        "share_precedents": True,
        "done": {"methods_computed": "all", "health_errors": 0, "review": "required"},
    }


def test_several_gaps_at_once_are_no_change_and_a_real_change_on_a_gap_still_is_one():
    body = validate(default_body(BACKGROUNDS) | {"methods": [["test", "gwp"]]}, BACKGROUNDS)
    old = _without(body, ("country_of_sale",), ("allowed_sources",), ("functional_unit", "secondary"),
                   ("pilots_per_family",), ("share_precedents",), ("done",))
    # The page saves the older revision as it reads it: nothing changed, no new revision.
    assert filled(old) == validate(filled(old), BACKGROUNDS)
    assert basis.profile_changes(old, validate(old, BACKGROUNDS)) == []
    # A gap is read as its meaning, not as whatever the newer revision says.
    assert basis.profile_changes(old, body) == ["functional unit"]  # "per kg of product" against ""
    assert basis.profile_changes(old, body | {"allowed_sources": ["product data"]}) == [
        "functional unit", "allowed sources"]
    assert basis.profile_changes(old, filled(old) | {"country_of_sale": "DE"}) == ["country of sale"]
    assert basis.profile_changes(old, filled(old) | {"budget_usd": 80.0, "pilots_per_family": 0}) == []
    # A setting this build does not know still counts when one side lacks it.
    assert basis.profile_changes(old, filled(old) | {"packaging_rule": "x"}) == ["packaging rule"]


def test_a_missing_distance_is_not_zero_kilometres():
    """The worker's briefing says "? km" for a missing distance, and the review frame leaves the line out, where 0 km
    is an instruction: a revision without the distance differs from every one with it."""
    body = validate(default_body(BACKGROUNDS), BACKGROUNDS)
    old = _without(body, ("transport_defaults", "distribution_km"))
    assert filled(old)["transport_defaults"] == {"mode": "lorry, unspecified"}
    assert basis.profile_changes(old, body | {"transport_defaults": {"distribution_km": 0.0, "mode": "lorry, unspecified"}}) \
        == ["distribution"]
    assert filled(_without(body, ("transport_defaults",)))["transport_defaults"] == {"mode": ""}


def test_sources_a_body_does_not_name_are_those_a_new_profile_allows():
    """Absent or null, as the readers take it (main/orchestration/briefing.ts ``allowedSources``); an empty list
    allows none, and a restricted list stays as it is."""
    def sources(**body):
        return validate(body, BACKGROUNDS)["allowed_sources"]

    three = ["product data", "knowledge base", "background database"]
    assert sources() == three
    assert sources(allowed_sources=None) == three
    assert sources(allowed_sources=[]) == []
    assert sources(allowed_sources=["background database", "product data"]) == ["product data", "background database"]
    # A stored empty list is kept as it was written, and is a change against the three a gap means.
    assert filled({"allowed_sources": []})["allowed_sources"] == []
    assert basis.profile_changes({"allowed_sources": []}, {}) == ["allowed sources"]


def test_filling_reads_a_revision_and_never_judges_it():
    stored = {"functional_unit": "1 kg", "transport_defaults": None, "roles": {"pilot": "m", "mapper": "x"}, "x": 1}
    before = copy.deepcopy(stored)
    out = filled(stored)
    assert stored == before  # the stored body is untouched
    # Values it holds stay as they are, also where they are not what validate writes today, and unknown keys stay.
    assert out["functional_unit"] == "1 kg" and out["transport_defaults"] is None and out["x"] == 1
    assert out["roles"] == {"pilot": "m", "mapper": "x", "classify": "", "follower": "", "review": "",
                            "research": ""}
    assert filled(None) is None and filled([1]) == [1] and filled("body") == "body"
    # A filled body holds copies: changing it changes no other.
    filled({})["stages"].append("x")
    assert filled({})["stages"] == [] and ABSENT["stages"] == []
