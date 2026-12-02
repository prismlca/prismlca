"""What an indicator is called in the document.

An indicator's identity is its method path — ``CML v4.8 2016 / acidification / acidification (incl.
fate, average Europe total, A&B)`` — and that path is what pins, contribution keys, chart keys and the
staleness records hold. What the document prints is a *name*: the shortest form still unique in its
family (`report_typst.indicator_labels`), and once the translation step has run, that name in the
report's language. A German report used to say "Versauerung" in every sentence a writer wrote and
"acidification" in every caption, table row and chart axis the renderer drew under them.

The printed names of the report's own indicators ride the snapshot under
``data["translations"]["indicators"]`` (path -> name). `report_translations` walks that map like any
other study-borne text, so collecting, storing and substituting the translation is the machinery the
study prose already uses, and the map sits under a root no placeholder can address. The path itself
is never touched; the methods chapter prints it beside the name, which is what keeps a translated name
traceable to the method it stands for.
"""
from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from prism_lca.engine import report_typst as rt


def _paths(data: dict[str, Any]) -> list[str]:
    """The report's indicators as method paths, in result order, each once."""
    rows = list(data.get("results") or []) + [
        r for subject in data.get("subjects") or [] for r in subject.get("results") or []
    ]
    seen: dict[str, None] = {}
    for row in rows:
        path = str((row or {}).get("method_label") or " / ".join((row or {}).get("method") or [])).strip()
        if path:
            seen.setdefault(path, None)
    return list(seen)


def labels(catalog: Iterable[Sequence[str]] | None, data: dict[str, Any]) -> dict[str, str]:
    """Full method path -> printed name, decided against the installed catalogue of the families in play.

    The report's own methods are added to the catalogue rather than replacing it: a method that has since
    been uninstalled still has to be named, and its family is then judged by what the report carries.
    """
    return rt.indicator_labels(
        [list(m) for m in (catalog or [])]
        + [r.get("method") or [] for r in data.get("results") or []]
        + [r.get("method") or [] for subject in data.get("subjects") or [] for r in subject.get("results") or []]
    )


def printed(table: dict[str, str], data: dict[str, Any]) -> dict[str, str]:
    """The report's own indicators -> the name the document prints for each, before any translation."""
    return {path: rt.short_method(path, table) or path for path in _paths(data)}


def stored(data: dict[str, Any]) -> dict[str, str]:
    """The printed names the snapshot carries — translated where the report has a translation."""
    names = (data.get("translations") or {}).get("indicators")
    return {str(k): str(v) for k, v in names.items() if v} if isinstance(names, dict) else {}


def name(data: dict[str, Any], path: str) -> str:
    """What the document calls the indicator at `path`.

    The snapshot's map where it has the path; otherwise the short name decided over the report's own
    indicators — a snapshot built before the map existed, or a caller handed a bare data dict.
    """
    path = str(path or "").strip()
    if not path:
        return ""
    known = stored(data).get(path)
    if known:
        return known
    table = rt.indicator_labels(r.get("method") or [] for r in data.get("results") or [])
    return rt.short_method(path, table) or path


def named(data: dict[str, Any], path: str) -> str:
    """The indicator as a writer should read it: the printed name, then the full path it stands for."""
    path = str(path or "").strip()
    printed_name = name(data, path)
    return f"“{printed_name}” ({path})" if printed_name and printed_name != path else f"“{path}”"
