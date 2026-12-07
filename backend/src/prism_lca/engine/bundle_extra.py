"""Bundle sections that a feature outside the core contributes for a model, and the registry of them.

The core's own sections (``bundle.SECTIONS``) are written and landed by the core. A feature that keeps data of its
own about a model — the orchestration mode keeps the model's assumptions and the knowledge entries applied to it —
registers a section here instead, so a bundle carries that data while the core never learns what it means:

* **Export.** ``write`` gets the model's name and returns a JSON-able payload, or ``None`` when the feature has
  nothing for that model. ``None`` leaves no file in the bundle: a model the feature never touched exports byte for
  byte as it did before the section existed. A section is not a part of its own in the export sheet: it travels
  with the core section of its kind (``travels_with``), so a preset or a choice that leaves that one out — "Graph
  only" — leaves the feature's record out too, a copy kept from an import included.
* **Import.** The core lands none of it. The file is kept verbatim beside the model, as a section from a newer
  PrismLCA is (``bundle_unknown``), and goes out again with the model's next export — unless ``write`` has a payload
  for the model by then, which replaces the kept copy. So a reader without the feature, or with it switched off,
  loses nothing on a round trip, and nothing is written into the feature's own store.

The registry imports the contributing modules lazily, as ``_store.per_model_stores`` does: a feature taken out takes
its line here with it.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from prism_lca import _log


@dataclass(frozen=True)
class ExtraSection:
    """One feature's section: its name, the schema number of the shape it writes, the writer, and the core section
    it is exported with."""

    name: str
    schema: int
    write: Callable[[str], Any | None]
    travels_with: str

    @property
    def file(self) -> str:
        return f"{self.name}.json"


def _never_failing(name: str, write: Callable[[str], Any | None]) -> Callable[[str], Any | None]:
    """A feature's record is an addition to the model's bundle: a store of the feature's that cannot be read (a
    damaged or newer file) leaves its section out, logged, instead of failing the export of the model itself."""

    def run(database: str) -> Any | None:
        try:
            return write(database)
        except Exception as exc:  # noqa: BLE001 - see above
            _log.swallowed(exc, f"bundle_extra.{name}")
            return None

    return run


def extra_sections() -> list[ExtraSection]:
    """Every registered section, in the order a bundle lists them."""
    from prism_lca.orchestration import bundle_section as orchestration

    # The assumptions behind a model's values and the knowledge they rest on are what the research log is for a
    # model built in the chat: they go where it goes.
    return [ExtraSection(orchestration.NAME, orchestration.SCHEMA, _never_failing(orchestration.NAME, orchestration.write),
                         travels_with="research_log")]


def extra_files() -> set[str]:
    """The member names of the registered sections: kept on import, never read as the core's own."""
    return {s.file for s in extra_sections()}
