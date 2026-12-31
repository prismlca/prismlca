"""The one-time move of a workspace's parameters from the old workspace-wide scope into its models.

Early versions kept one set of parameters, parameter groups and scenarios for the whole workspace; since then each
belongs to a model (``engine/params.py``). A workspace from that time is taken over when it is opened.
"""
from __future__ import annotations

from prism_lca import _log
from prism_lca.engine import params
from prism_lca.engine.bootstrap import get_bd


def _foreground_databases() -> list[str]:
    from prism_lca.engine.guardrails import is_read_only

    bd = get_bd()
    return [n for n in bd.databases if not is_read_only(n)]


def migrate_project_to_models() -> bool:
    """One-time migration from the old project-global scope to per-model scope.

    Copies every legacy ``ProjectParameter`` (and the legacy flat parameter-groups and scenarios)
    into EVERY foreground model as model-scoped copies, then deletes the project-global originals.
    Guarded by a marker file so it runs once — written only when something WAS migrated. A project
    with nothing legacy in it gets no file: the check is a few row counts, and a marker on every fresh
    installation would be a permanent trace of a migration that never concerned it. If no foreground
    model exists yet, it is a no-op and runs again once one does. Returns True if it actually migrated."""
    import json
    from pathlib import Path

    bd = get_bd()
    marker = Path(bd.projects.dir) / "prism_meta" / "param_scope_migrated.json"
    if marker.exists():
        return False

    ProjectParameter, _AP, _G, _params = params._P()
    legacy_params = list(ProjectParameter.select())
    from prism_lca.engine import parameter_groups
    from prism_lca.engine.scenarios import ScenarioStore

    legacy_groups = parameter_groups._legacy_flat()  # untagged {id,name,order} entries
    legacy_scenarios = ScenarioStore()._legacy_untagged()  # untagged scenario entries
    if not legacy_params and not legacy_groups and not legacy_scenarios:
        return False  # nothing legacy here — and no marker to say so (see docstring)

    targets = _foreground_databases()
    if not targets:
        return False  # no model yet — leave legacy data untouched, retry later

    # Back up the raw stores before we mutate them (bw2data deletes are irreversible).
    _backup_pre_scope()

    DatabaseParameter, parameters = params._DB()
    for db in targets:
        # Groups: fresh id per model, remap parameter group_id refs onto the new ids.
        id_map: dict[str, str] = {}
        for g in sorted(legacy_groups, key=lambda x: x.get("order", 0)):
            id_map[g["id"]] = parameter_groups.create(db, g["name"])["id"]
        # Parameters.
        entries = []
        metas: dict[str, dict] = {}
        for p in legacy_params:
            e: dict = {"name": p.name}
            if p.formula:
                e["formula"] = p.formula
            if p.amount is not None:
                e["amount"] = p.amount
            entries.append(e)
            data = dict(p.data or {})
            label = data.pop("group", None)  # legacy free-text label
            gid = data.get("group_id")
            if gid and gid in id_map:
                data["group_id"] = id_map[gid]
            elif label:  # resolve a free-text label to a (new) group in this model
                data["group_id"] = parameter_groups.find_or_create(db, str(label))["id"]
            metas[p.name] = data
        if entries:
            parameters.new_database_parameters(entries, db, overwrite=True)
            for name, data in metas.items():
                pp = params._get_row(db, name)
                if pp is not None:
                    pp.data = data
                    pp.save()
        # Scenarios.
        store = ScenarioStore()
        for s in legacy_scenarios:
            store.create(db, s.get("name", "Scenario"), s.get("description", ""), s.get("overrides", {}))

    # Drop the project-global originals now that every model has its copy.
    for p in legacy_params:
        p.delete_instance()
    parameter_groups._drop_legacy_flat()
    ScenarioStore()._drop_legacy_untagged()

    try:
        params.recalc_all()
    except Exception as exc:  # noqa: BLE001 - never let a migration recalc break startup
        _log.swallowed(exc, "migrate_project_to_models")

    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text(json.dumps({"migrated": True, "models": targets}), encoding="utf-8")
    return True


def _backup_pre_scope() -> None:
    import shutil
    from pathlib import Path

    bd = get_bd()
    dest = Path(bd.projects.dir) / "prism_meta" / "backup_pre_scope"
    dest.mkdir(parents=True, exist_ok=True)
    meta = Path(bd.projects.dir) / "prism_meta"
    for fname in ("parameter_groups.json", "scenarios.json"):
        src = meta / fname
        if src.exists():
            shutil.copy2(src, dest / fname)
    # The bw2data parameters live in the project's SQLite file.
    for db_file in Path(bd.projects.dir).glob("*.db"):
        try:
            shutil.copy2(db_file, dest / db_file.name)
        except Exception as exc:  # noqa: BLE001 - best-effort backup
            _log.swallowed(exc, "_backup_pre_scope")
