"""The fence around the orchestration mode, on the backend side.

The mode must stay removable: switched off, emptied, or taken out with its package. So nothing outside
``prism_lca/orchestration/`` imports from it except the files listed here — each one a registration that
goes with it. A new docking point is a visible line in this list, in the same diff that needs it.

And the package itself never reaches the paths that write a model: in this step it only reads the
workspace, so "switching it off leaves every model untouched" holds by construction, not by care.
"""
from __future__ import annotations

import ast
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "prism_lca"
PACKAGE = "prism_lca.orchestration"

#: Files outside the package that may import it, and why.
ALLOWLIST = {
    "api/v1/router.py": "mounts the /api/v1/orchestration routes",
    "api/v1/projects.py": "opening a workspace, or restoring a backup over the open one, interrupts the runs its "
    "records say are working while no run holds it — what the app start does for the workspace it starts in",
    "engine/_store.py": "registers a product's binding to its model, so renaming or deleting the model moves it, and "
    "changing it outside a run makes a reviewed or accepted model outdated",
    "engine/bundle_extra.py": "registers the bundle section that carries a bound model's assumptions and the "
    "knowledge entries applied to it; the core keeps it verbatim on import and never reads it",
}

#: Modules the package must not import: they write models or their per-model stores.
MODEL_WRITERS = (
    "prism_lca.engine.commands",
    "prism_lca.engine.brightway_repository",
    "prism_lca.engine.model",
    "prism_lca.engine.bundle",
    "prism_lca.engine.library",
    "prism_lca.engine.model_restore",
    "prism_lca.engine.model_from_archive",
)


def _imports(path: Path) -> set[str]:
    """Absolute module names a file imports, relative imports resolved against its package."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    rel = path.relative_to(SRC.parent).with_suffix("")
    package = list(rel.parts[:-1]) if rel.name != "__init__" else list(rel.parts[:-1])
    out: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            out.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package[: len(package) - node.level + 1]
                module = ".".join(base + ([node.module] if node.module else []))
            else:
                module = node.module or ""
            out.add(module)
            out.update(f"{module}.{a.name}" for a in node.names)
    return out


def _is_orchestration(module: str) -> bool:
    return module == PACKAGE or module.startswith(PACKAGE + ".")


def test_only_the_allowlist_imports_the_orchestration_package():
    offenders = []
    for path in SRC.rglob("*.py"):
        rel = path.relative_to(SRC).as_posix()
        if rel.startswith("orchestration/"):
            continue
        if any(_is_orchestration(m) for m in _imports(path)) and rel not in ALLOWLIST:
            offenders.append(rel)
    assert not offenders, (
        f"{offenders} import from prism_lca.orchestration. The core must not depend on the orchestration mode "
        "(it has to stay removable). If this is a registration that goes with the mode, add the file to "
        "ALLOWLIST here with the reason; otherwise move the code into the orchestration package."
    )


def test_allowlist_entries_still_exist_and_still_import_it():
    for rel in ALLOWLIST:
        path = SRC / rel
        assert path.exists(), f"{rel} is on the allowlist but gone — take it off."
        assert any(_is_orchestration(m) for m in _imports(path)), (
            f"{rel} no longer imports the orchestration package — take it off the allowlist."
        )


def test_the_package_never_reaches_a_model_writer():
    offenders = {}
    for path in (SRC / "orchestration").rglob("*.py"):
        bad = sorted(m for m in _imports(path) if any(m == w or m.startswith(w + ".") for w in MODEL_WRITERS))
        if bad:
            offenders[path.relative_to(SRC).as_posix()] = bad
    assert not offenders, (
        f"The orchestration package imports model writers: {offenders}. Switching the mode off must leave every "
        "model untouched; building models goes through the API like any other client, not around it."
    )
