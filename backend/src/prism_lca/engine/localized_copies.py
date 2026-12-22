"""Which processes an export of a model carries are copies of background datasets.

Localize copies a background dataset into the model as an editable process, with its whole inventory
(ADR-012). From then on it is the model's own process, and a bundle or a spreadsheet of the model writes it
out in full, unlike the datasets the model links to, which stay references. The person exporting is told
which ones those are.

A copy carries no mark of its origin, so it is recognised by what Localize gives it: the name, reference
product and location of a dataset in an installed background database. A copy renamed since, or one whose
database is not installed here, is not recognised, and a process that shares all three by chance is; the
export dialog says what the recognition goes by.
"""
from __future__ import annotations

from prism_lca.engine import bundle
from prism_lca.engine.backgrounds.common import is_background
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.locations import safe_location

#: SQLite takes a limited number of variables per query.
_CHUNK = 500
#: What Duplicate appends to a process's name; a duplicated copy carries the same inventory.
_DUPLICATE_SUFFIX = " (copy)"


def _identity(name: str, product: str | None, location: str | None) -> tuple[str, str, str]:
    """What a copy shares with its original, with the location as Localize stores it."""
    return name, product or "", str(safe_location(location) or "GLO")


def _original_name(name: str) -> str:
    while name.endswith(_DUPLICATE_SUFFIX):
        name = name[: -len(_DUPLICATE_SUFFIX)]
    return name


def find(database: str) -> list[dict]:
    """The localized copies an export of ``database`` carries, by name: its own processes, and the datasets
    of "My processes" it draws on (``library`` true — they travel only with the bundle's library section)."""
    from bw2data.backends import ActivityDataset as AD

    bundle.model_or_refuse(database)
    own = [
        (row.name or "", row.product, row.location, False)
        for row in AD.select(AD.name, AD.product, AD.location).where(AD.database == database)
    ]
    own += [
        (act.get("name") or "", act.get("reference product"), act.get("location"), True)
        for act in bundle.library_closure(database)
    ]
    backgrounds = [name for name in get_bd().databases if is_background(name)]
    names = sorted({_original_name(name) for name, *_ in own} | {name for name, *_ in own})
    originals: dict[tuple[str, str, str], set[str]] = {}
    # Columns only: loading a background's datasets themselves would take seconds.
    for i in range(0, len(names) if backgrounds else 0, _CHUNK):
        rows = AD.select(AD.name, AD.product, AD.location, AD.database).where(
            AD.database.in_(backgrounds), AD.name.in_(names[i : i + _CHUNK])
        )
        for row in rows:
            originals.setdefault(_identity(row.name, row.product, row.location), set()).add(row.database)

    found = []
    for name, product, location, library in own:
        sources = originals.get(_identity(name, product, location)) or originals.get(
            _identity(_original_name(name), product, location)
        )
        if sources:
            found.append(
                {"name": name, "location": location or "", "databases": sorted(sources), "library": library}
            )
    return sorted(found, key=lambda c: (c["library"], c["name"], c["location"]))
