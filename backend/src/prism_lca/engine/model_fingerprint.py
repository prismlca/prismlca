"""A model's content fingerprint: one hash that says whether two reads saw the same model.

Responsible for reading everything that makes up a foreground model — its processes and exchanges, its
parameters, scenarios, reference, study metadata and tags, and what it draws on upstream — into canonical
JSON, and hashing it part by part. An unattended run checks with it that the model a review saw and a gate
passed is exactly the model it publishes: any edit in between changes the hash, and ``parts`` says where.

**Canonical form.** Every part is ``json.dumps(..., sort_keys=True, separators=(",", ":"), default=str)``
over a normalised value. Numbers are normalised to floats, so an amount stored as ``1`` by one writer and as
``1.0`` by a recalculation hashes the same, and ``-0.0`` becomes ``0.0``; a float is then written by
``json``, which uses ``repr`` — the shortest text that reads back as the same double, so one stored value
always gives one text. Tuples become lists, sets sorted lists. Lists whose order means nothing (activities,
exchanges, parameters, scenarios, tags) are sorted; the order of a value's own list (a flow's categories,
a study's limitations) is kept, because there it is content.

**What is left out.** What changes without the model changing: database row ids (a delete and its undo
bring back the same process under a new id), ``modified``/``processed`` stamps, local file paths and import
times of a background, and the placeholder parameters bw2data adds with a random name. A model's name is not
left out — its own exchanges link to it by name — so a renamed model has another fingerprint.

**Upstream.** A read-only database the model links to (a background) is identified by its name, the
registry fields that say which release it is (provider, label, version, system model, the flow-mapping
report of its import), whether its import completed, and its activity count — hashing an inventory of
hundreds of thousands of exchanges on every check would be the wrong price. A writable one (the library
"My processes", another model) is read like the model itself, but only the processes the model actually
reaches, followed link by link with a visited set: an unrelated import into the library must not
invalidate a gate. The biosphere is identified by name and its flow-list revision and count.

**Many models at once.** A :class:`Reader` reads what several fingerprints share once: the tag, scenario and
parameter-group files (across holds too, engine/store_files.py), the project's parameters, a background's identity (its activity count is a query over the
whole background), the library processes the models reach, and whether a process their inputs name exists. Every
entry point goes through one, so a model fingerprinted alone and one of ten thousand get the same hash by the same
code. The reference process is ranked from the rows already read, by the rule ``model.reference_candidates`` ranks
by (engine/reference_rank.py, on the same bw2data nodes), rather than by asking for every input's node one by one.

**A cheap stand-in.** engine/fingerprint_witness.py tells for many models at once, without reading them, whether
their hash can have moved. Whoever makes a part read something new gives it a witness there too; a test holds
the two lists of parts together.

**Locks.** It only reads and takes no lock. A caller that needs one consistent state holds
``lca._LCA_LOCK`` and then ``commands.PROJECT_LOCK``, in that order: a parameter window holds the LCA lock
from apply to restore, so under it the read never sees a scenario's temporary values. A reader keeps what it
read, so it lives no longer than that state: one per hold.
"""
from __future__ import annotations

import hashlib
import json
import numbers
import re
from collections.abc import Iterable
from typing import Any

from prism_lca import _log
from prism_lca.engine import model, params, reference_rank
from prism_lca.engine.backgrounds.common import (
    BIOSPHERE_DB,
    COMPLETE_KEY,
    REGISTRY_KEY,
    infer_from_name,
)
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.guardrails import is_read_only
from prism_lca.engine.reference_rank import REF_QUANTITY_KEY
from prism_lca.engine.store_files import StoreFiles
from prism_lca.engine.study import StudyMetaStore
from prism_lca.engine.tags import TagStore
from prism_lca.errors import PrismError

#: Bumped whenever what goes into a part changes, so an old fingerprint never compares equal by accident.
SCHEMA = 1

#: Activity fields that are not content: the row id (a new one after delete + undo) and the database, which
#: every row of one listing shares. bw2data keeps no timestamp on an activity; ``modified`` is left out in
#: case an import brings one along.
_ACTIVITY_SKIP = frozenset({"id", "database", "modified"})
#: Exchange fields the listing writes itself: the link from the row's columns, the owner by grouping.
_EXCHANGE_SKIP = frozenset({"input", "output", "id", "modified"})
#: The registry fields that say which release a background is. Not ``imported_at`` or ``source_path``: the
#: same release imported again from another folder is the same inventory. Not ``citation``: prose derived
#: from the version.
_BACKGROUND_FIELDS = ("provider", "label", "version", "system_model", "flow_mapping")
#: How many values go into one ``IN (…)`` query, well under SQLite's variable limit.
_CHUNK = 500
#: The placeholder bw2data puts into an activity's parameter group the first time an exchange of it gets a
#: formula (``ActivityParameter.insert_dummy``): a random name, no meaning — the formula itself is hashed
#: with the exchange.
_DUMMY_PARAMETER = re.compile(r"^__dummy_[0-9a-f]+__$")


# --- canonical JSON ------------------------------------------------------------------------------------
def _canon(value: Any) -> Any:
    """``value`` with every number a float, every tuple a list and every set a sorted list (see the
    module docstring)."""
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, numbers.Real):  # int, float and numpy's scalars alike
        number = float(value)
        return 0.0 if number == 0 else number
    if isinstance(value, dict):
        return {str(k): _canon(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_canon(v) for v in value]
    if isinstance(value, (set, frozenset)):
        return sorted((_canon(v) for v in value), key=_dumps)
    return value  # serialised by `default=str`


def _dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _digest(value: Any) -> str:
    return hashlib.sha256(_dumps(_canon(value)).encode("utf-8")).hexdigest()


def _sorted(items: Iterable[Any]) -> list:
    """A list whose order means nothing, in the one order its canonical texts give it."""
    return sorted((_canon(i) for i in items), key=_dumps)


def _chunks(values: Iterable, size: int = _CHUNK) -> Iterable[list]:
    items = sorted(values)
    for start in range(0, len(items), size):
        yield items[start : start + size]


# --- processes -----------------------------------------------------------------------------------------
def _exchanges(database: str, codes: set[str] | None = None) -> list[tuple]:
    """The exchange rows ``(output code, input database, input code, type, data)`` of ``database`` — all of them,
    or those of the processes ``codes``."""
    get_bd()
    from bw2data.backends import ExchangeDataset as ED

    query = ED.select(ED.output_code, ED.input_database, ED.input_code, ED.type, ED.data).where(
        ED.output_database == database
    )
    if codes is None:
        return list(query.tuples())
    return [row for chunk in _chunks(codes) for row in query.where(ED.output_code.in_(chunk)).tuples()]


def _activities(database: str, codes: set[str]) -> list[tuple[str, dict]]:
    """The activity rows ``(code, data)`` of the processes ``codes`` of ``database`` that exist.

    One query per 500 codes rather than one per process: the library a model links into may be large, and the
    walk upstream asks for a few processes of it at a time."""
    get_bd()
    from bw2data.backends import ActivityDataset as AD

    query = AD.select(AD.code, AD.data).where(AD.database == database)
    return [row for chunk in _chunks(codes) for row in query.where(AD.code.in_(chunk)).tuples()]


def _process_rows(
    acts: list[tuple[str, dict]], exs: list[tuple]
) -> tuple[list[dict], dict[str, list[tuple[str, str, str]]]]:
    """The processes as canonical rows sorted by code, each with its exchanges sorted, and per output code the
    links its exchanges make as ``(type, database, code)`` — those of an exchange whose process is gone too."""
    by_code: dict[str, list[dict]] = {}
    links: dict[str, list[tuple[str, str, str]]] = {}
    for out_code, in_db, in_code, ex_type, data in exs:
        fields = {k: v for k, v in (data or {}).items() if k not in _EXCHANGE_SKIP}
        kind = str(fields.get("type") or ex_type or "")
        by_code.setdefault(out_code, []).append({**fields, "type": kind, "input": [in_db, in_code]})
        links.setdefault(out_code, []).append((kind, in_db, in_code))
    rows = []
    for code, data in acts:
        fields = {k: v for k, v in (data or {}).items() if k not in _ACTIVITY_SKIP}
        rows.append({**fields, "code": code, "exchanges": _sorted(by_code.get(code, []))})
    rows.sort(key=lambda r: r["code"])
    return [_canon(r) for r in rows], links


# --- reference -----------------------------------------------------------------------------------------
def _reference(database: str, nodes: dict[str, Any], exs: list[tuple]) -> dict:
    """The reference process the app picks (the first of ``model.reference_candidates``) and the reference
    quantity (``model.find_reference_quantity``), from the model's nodes by code and its exchange rows — by the
    rule of engine/reference_rank.py on the same bw2data nodes, so the same model always gives the same hash."""
    marked = reference_rank.stated(nodes)
    quantity = None
    if marked is not None:
        node = nodes[marked]
        quantity = {"code": node.get("code"), "name": node.get("name"), **dict(node.get(REF_QUANTITY_KEY))}
    return {"process": reference_rank.reference_process(database, nodes, exs), "quantity": quantity}


# --- one reader for many models ------------------------------------------------------------------------
class Reader:
    """Reads model fingerprints, each thing several of them share once (see the module docstring).

    A reader keeps what it read: it lives no longer than one consistent state — the caller's hold. One per
    hold, one per fingerprint of a single model. It keeps a thing only once it is read whole, so a model whose
    read fails leaves nothing half-read behind for the next one. ``files``: the tag, scenario and parameter-group
    files of a pass that spans several holds (engine/store_files.py), so each is parsed once for all of them."""

    def __init__(self, files: StoreFiles | None = None) -> None:
        self.bd = get_bd()
        self._files = files or StoreFiles()
        self._model_tags: dict[str, dict[str, list[dict]]] = {}
        self._project: list | None = None
        self._counts: dict[str, int] = {}
        self._identities: dict[tuple[str, str], dict] = {}
        self._processes: dict[tuple[str, str], tuple[dict | None, list[tuple[str, str, str]]]] = {}
        self._linked_parameters: dict[str, str] = {}
        self._present: set[tuple[str, str]] = set()

    # -- entry points
    def compute(self, database: str, methods: list[tuple | list] | None = None) -> tuple[dict, list[str]]:
        """:func:`compute`, and every database it read besides the model (:func:`model_hash_and_reads`)."""
        name = _require_model(self.bd, database)
        own = self._own(name)
        upstream = self._upstream(name, [link for links in own["links"].values() for link in links])
        parts = self._parts(name, own, upstream)
        model_hash = _digest(parts)
        methods_hash = _methods_digest(self.bd, methods) if methods is not None else None
        # The biosphere even where the workspace has none yet: once imported it is part of every hash.
        reads = {BIOSPHERE_DB, *upstream["biosphere"], *upstream["backgrounds"], *upstream["linked"]}
        reads.update(db for db, _code in upstream["missing"])
        return {
            "schema": SCHEMA,
            "model": model_hash,
            "methods": methods_hash,
            "fingerprint": _digest({"schema": SCHEMA, "model": model_hash, "methods": methods_hash}),
            "parts": parts,
        }, sorted(reads)

    def _parts(self, name: str, own: dict, upstream: dict) -> dict[str, str]:
        return {**self._own_parts(name, own, project=True), "upstream": _digest(upstream)}

    def model_state(self, database: str) -> tuple[str, str]:
        """The model hash, and a digest of what a person modelled: the model's own content and the processes it
        reaches in databases that can change. The second stays the same under another background or other project
        parameters: it says whether the model changed, not whether its results would."""
        name = _require_model(self.bd, database)
        own = self._own(name)
        upstream = self._upstream(name, [link for links in own["links"].values() for link in links])
        parts = self._parts(name, own, upstream)
        modelled = {**parts, "parameters": _digest(self._parameters(name, project=False)),
                    "upstream": {db: linked["processes"] for db, linked in upstream["linked"].items()}}
        return _digest(parts), _digest({"schema": SCHEMA, **modelled})

    def model_hash_and_reads(self, database: str) -> tuple[str, list[str]]:
        result, reads = self.compute(database)
        return result["model"], reads

    def content_digest(self, database: str) -> str:
        name = _require_model(self.bd, database)
        return _digest({"schema": SCHEMA, **self._own_parts(name, self._own(name), project=False)})

    def model_tags(self, database: str) -> dict[str, list[dict]]:
        """``TagStore.model_items`` of the model, from the tag file read once for every model."""
        if database not in self._model_tags:
            tag_map, under_prefix = self._files.tags()
            under = {key: tag_map[key] for key in under_prefix.get(database, [])}
            self._model_tags[database] = TagStore().model_items(database, under) if under else {}
        return self._model_tags[database]

    def store_shares(self, database: str) -> dict[str, Any]:
        """What the stores kept in one file for the workspace hold of the model, as their ``snapshot_database`` gives
        it, from files read once for every model (engine/restore_point.py)."""
        tag_map, under_prefix = self._files.tags()
        under = {key: tag_map[key] for key in under_prefix.get(database, [])}
        return {"tags": TagStore().snapshot_database(database, under) if under else {},
                "tag_groups": self._files.tag_groups_by_model().get(database, []),
                "parameter_groups": self._files.parameter_groups_by_model().get(database, []),
                "scenarios": self._files.scenarios_by_model().get(database, [])}

    def background_release(self, name: str) -> dict:
        """What identifies the background ``name`` in a fingerprint: its release and activity count."""
        return self._identity("background", name)

    # -- the model itself
    def _own(self, name: str) -> dict:
        """The model's processes as rows and as bw2data nodes, its exchange rows and the links they make."""
        from bw2data.backends import ActivityDataset as AD

        docs = list(AD.select().where(AD.database == name))
        exs = _exchanges(name)
        rows, links = _process_rows([(doc.code, doc.data) for doc in docs], exs)
        # After the rows: a node writes its code, database and id into the data it is given.
        node = self.bd.Database(name).node_class
        return {"rows": rows, "links": links, "exs": exs, "nodes": {doc.code: node(doc) for doc in docs}}

    def _own_parts(self, name: str, own: dict, *, project: bool) -> dict[str, str]:
        self._require_inputs(name, own)
        return {
            "processes": _digest(own["rows"]),
            "parameters": _digest(self._parameters(name, project=project)),
            "scenarios": _digest(self._scenarios(name)),
            "reference": _digest(_reference(name, own["nodes"], own["exs"])),
            "study": _digest(StudyMetaStore().get(name)),
            "tags": _digest(_sorted([key, _sorted(tags)] for key, tags in self.model_tags(name).items())),
        }

    def _require_inputs(self, name: str, own: dict) -> None:
        """Every input of a process that the reference is ranked over names a process that exists: bw2data
        answers an input that names nothing with ``UnknownObject``, and so does the fingerprint, rather than
        hash a model the app cannot rank."""
        from bw2data.backends import ActivityDataset as AD
        from bw2data.errors import UnknownObject

        nodes = own["nodes"]
        wanted: dict[str, set[str]] = {}
        for out_code, in_db, in_code, _type, data in own["exs"]:
            if out_code in nodes and (data or {}).get("type") == "technosphere" and in_db != name:
                if (in_db, in_code) not in self._present:
                    wanted.setdefault(in_db, set()).add(in_code)
        for db, codes in wanted.items():
            if db in self.bd.databases:
                for chunk in _chunks(codes):
                    query = AD.select(AD.code).where((AD.database == db) & AD.code.in_(chunk))
                    self._present.update((db, code) for (code,) in query.tuples())
        for out_code, in_db, in_code, _type, data in own["exs"]:
            if out_code in nodes and (data or {}).get("type") == "technosphere":
                if (in_code not in nodes) if in_db == name else ((in_db, in_code) not in self._present):
                    raise UnknownObject(f"Process '{out_code}' of '{name}' takes an input from {in_db}/{in_code}, "
                                        "which does not exist.")

    # -- parameters, scenarios
    def _parameters(self, database: str, *, project: bool) -> dict:
        """The model's own parameters (with the name of the group each belongs to), the activity parameters of
        its processes, and — for the model itself — the project-wide ones its formulas can also reach."""
        from bw2data.parameters import ActivityParameter, ProjectParameter

        groups = self._files.parameter_groups_by_model().get(database, [])
        own = [
            {k: p.get(k) for k in ("name", "amount", "formula", "group", "unit", "description", "rule")}
            for p in params.list_params(database, groups=groups)
        ]
        per_activity = [
            {"group": a.group, "code": a.code, "name": a.name, "amount": a.amount, "formula": a.formula or None}
            for a in ActivityParameter.select().where(ActivityParameter.database == database)
            if not _DUMMY_PARAMETER.match(a.name or "")
        ]
        out: dict = {"database": _sorted(own), "activity": _sorted(per_activity)}
        if project:
            if self._project is None:
                self._project = _sorted(
                    {"name": p.name, "amount": p.amount, "formula": p.formula or None}
                    for p in ProjectParameter.select()
                )
            out["project"] = self._project
        return out

    def _scenarios(self, database: str) -> list:
        entries = self._files.scenarios_by_model().get(database, [])
        return _sorted({k: v for k, v in entry.items() if k != "database"} for entry in entries)

    # -- upstream
    def _upstream(self, database: str, links: list[tuple[str, str, str]]) -> dict:
        """What the model draws on, followed from its links (see the module docstring)."""
        bd = self.bd
        biosphere = {BIOSPHERE_DB} if BIOSPHERE_DB in bd.databases else set()
        backgrounds: set[str] = set()
        missing: set[tuple[str, str]] = set()
        reached: dict[str, list[dict]] = {}
        seen: set[tuple[str, str]] = set()
        frontier: dict[str, set[str]] = {}

        def follow(found: list[tuple[str, str, str]]) -> None:
            for kind, db, code in found:
                if db == database:
                    continue  # the model itself is read whole
                if db not in bd.databases:
                    missing.add((db, code))
                elif not is_read_only(db):
                    if (db, code) not in seen:
                        seen.add((db, code))
                        frontier.setdefault(db, set()).add(code)
                elif kind == "biosphere":
                    biosphere.add(db)
                else:
                    backgrounds.add(db)

        follow(links)
        while frontier:
            db = min(frontier)
            codes = frontier.pop(db)
            rows, more = self._linked(db, codes)
            reached.setdefault(db, []).extend(rows)
            missing.update((db, code) for code in codes - {r["code"] for r in rows})
            follow(more)
        return {
            "biosphere": {name: self._identity("biosphere", name) for name in sorted(biosphere)},
            "backgrounds": {name: self._identity("background", name) for name in sorted(backgrounds)},
            "linked": {
                name: {
                    "processes": _digest(sorted(rows, key=lambda r: r["code"])),
                    "parameters": self._linked_parameters_digest(name),
                }
                for name, rows in sorted(reached.items())
            },
            "missing": sorted([db, code] for db, code in missing),
        }

    def _linked(self, database: str, codes: set[str]) -> tuple[list[dict], list[tuple[str, str, str]]]:
        """The rows of those of ``codes`` that exist in the writable ``database``, and the links the exchanges of
        all of ``codes`` make — each process read once per reader."""
        new = {code for code in codes if (database, code) not in self._processes}
        if new:
            rows, links = _process_rows(_activities(database, new), _exchanges(database, new))
            by_code = {row["code"]: row for row in rows}
            for code in new:
                self._processes[(database, code)] = (by_code.get(code), links.get(code, []))
        rows, more = [], []
        for code in codes:
            row, links = self._processes[(database, code)]
            if row is not None:
                rows.append(row)
            more.extend(links)
        return rows, more

    def _linked_parameters_digest(self, database: str) -> str:
        if database not in self._linked_parameters:
            self._linked_parameters[database] = _digest(self._parameters(database, project=False))
        return self._linked_parameters[database]

    def _identity(self, kind: str, name: str) -> dict:
        """A background by its release, a biosphere by its flow-list revision — each with its activity count."""
        if (kind, name) not in self._identities:
            from prism_lca.engine.ecoinvent import (
                BIO_FLOW_COUNT_KEY,
                BIO_REVISION_KEY,
                SYNC_PENDING_KEY,
            )

            meta = dict(self.bd.databases.get(name) or {})
            if name not in self._counts:
                self._counts[name] = len(self.bd.Database(name))
            if kind == "biosphere":
                keys = (BIO_REVISION_KEY, BIO_FLOW_COUNT_KEY, SYNC_PENDING_KEY)
                identity = {**{k: meta[k] for k in keys if k in meta}, "activities": self._counts[name]}
            else:
                registry = meta.get(REGISTRY_KEY)
                if not registry:
                    # A background imported before the registry existed: the entry it would be given, derived
                    # here without writing it, so the identity is the same before and after someone asks for it.
                    inferred = infer_from_name(name)
                    registry = inferred.as_dict() if inferred else {}
                identity = {
                    **{k: registry.get(k) for k in _BACKGROUND_FIELDS if k in registry},
                    "complete": bool(meta.get(COMPLETE_KEY)),
                    "activities": self._counts[name],
                }
            self._identities[(kind, name)] = identity
        return self._identities[(kind, name)]


# --- methods -------------------------------------------------------------------------------------------
def _flow_keys(ids: set[int]) -> dict[int, list[str]]:
    """``(database, code)`` of each node id. A factor stored against an id is hashed by what the id names:
    a flow written again under a new id leaves the hash alone, and an id reused for another flow does not
    pass for the old one."""
    get_bd()
    from bw2data.backends import ActivityDataset as AD

    out: dict[int, list[str]] = {}
    for chunk in _chunks(ids):
        for node_id, db, code in AD.select(AD.id, AD.database, AD.code).where(AD.id.in_(chunk)).tuples():
            out[node_id] = [db, code]
    return out


def _methods(bd, methods: list) -> list:
    """Per method, sorted by name: its name, unit and characterisation factors (sorted)."""
    from prism_lca.engine.method_lookup import resolve_method

    out = []
    for name in sorted({resolve_method(m) for m in methods}):
        try:
            factors = list(bd.Method(name).load())
        except Exception as exc:  # noqa: BLE001 - a method registered but never written has no factors
            _log.swallowed(exc, "model_fingerprint._methods")
            factors = None
        cfs = None
        if factors is not None:
            keys = _flow_keys({cf[0] for cf in factors if isinstance(cf[0], int)})
            cfs = _sorted(
                [keys.get(cf[0], {"id": cf[0]}) if isinstance(cf[0], int) else list(cf[0]), *cf[1:]]
                for cf in factors
            )
        out.append({"name": list(name), "unit": (bd.methods.get(name) or {}).get("unit"), "cfs": cfs})
    return out


# --- entry point ---------------------------------------------------------------------------------------
def _require_model(bd, database: str) -> str:
    """The exact name of an existing, writable model. A fingerprint names what it hashed exactly, so a name
    the app would match loosely elsewhere is answered with the name it meant, not hashed in its place."""
    if database not in bd.databases:
        meant = model._db_or_404(bd, database)  # raises the usual 404 when nothing is close
        raise PrismError(
            f"Database '{database}' not found in the active workspace.",
            code="database_not_found",
            status_code=404,
            hint=f"Did you mean '{meant}'? A fingerprint takes the model's exact name.",
        )
    if is_read_only(database):
        raise PrismError(
            f"'{database}' is a read-only database, not a model.",
            code="not_a_model",
            status_code=409,
            hint="Fingerprint the model that draws on it; that identifies the background by its release.",
        )
    return database


#: Digests of method sets, keyed on everything a digest is read from (see :func:`_methods_key`).
_METHODS_MEMO: dict[tuple, str] = {}
_METHODS_MEMO_SIZE = 32


def _methods_key(bd, methods: list) -> tuple:
    """What a methods digest depends on: per method its registry entry and its stored factors file — bw2data
    writes that file anew (into a fresh file, renamed into place) on every write, so its inode, size and time
    move — and the registry marks of every database, which the factors' flow ids are resolved against.
    Equal keys mean equal digests; reading 25 methods' factors costs half a second, a key a few milliseconds."""
    from prism_lca.engine.lca_generation import registry_marks
    from prism_lca.engine.method_lookup import resolve_method

    marks = []
    for name in sorted({resolve_method(m) for m in methods}):
        method = bd.Method(name)
        path = bd.projects.dir / method._intermediate_dir / (method.filename + ".pickle")
        try:
            st = path.stat()
            stamp: tuple | None = (st.st_ino, st.st_mtime_ns, st.st_size)
        except OSError:
            stamp = None
        marks.append((name, _dumps(bd.methods.get(name)), stamp))
    return (str(bd.projects.current), tuple(marks), tuple(sorted(registry_marks().items())))


def _methods_digest(bd, methods: list) -> str:
    key = _methods_key(bd, methods)
    digest = _METHODS_MEMO.get(key)
    if digest is None:
        digest = _digest(_methods(bd, methods))
        if len(_METHODS_MEMO) >= _METHODS_MEMO_SIZE:
            _METHODS_MEMO.clear()
        _METHODS_MEMO[key] = digest
    return digest


def methods_digest(methods: list[tuple | list] | None) -> str | None:
    """The ``methods`` part of :func:`compute` alone: what a check stamps when it relies on those methods."""
    return _methods_digest(get_bd(), methods) if methods is not None else None


def content_digest(database: str) -> str:
    """The hash of what the model itself holds — processes, its own parameters, scenarios, reference, study
    metadata, tags — without what it draws on upstream and without the project-wide parameters.

    What a restore point is checked against: a model put back from one has this digest again, whatever happened
    to the background or the library meanwhile, while :func:`compute` would differ for those reasons too."""
    return Reader().content_digest(database)


def compute(database: str, methods: list[tuple | list] | None = None) -> dict:
    """The fingerprint of model ``database`` and, with ``methods``, of those LCIA methods.

    Returns ``{"schema", "model", "methods", "fingerprint", "parts"}``: ``parts`` maps ``processes``,
    ``parameters``, ``scenarios``, ``reference``, ``study``, ``tags`` and ``upstream`` to a sha256 each;
    ``model`` hashes ``parts``; ``methods`` is None without methods; ``fingerprint`` hashes the schema, the
    model and the methods. Reads only and takes no lock — see the module docstring for the caller's.
    """
    return Reader().compute(database, methods)[0]


def model_hash_and_reads(database: str) -> tuple[str, list[str]]:
    """The ``model`` hash of :func:`compute` and every database it read besides the model (the biosphere — also
    one not imported yet —, the backgrounds, the writable databases it reached, the ones it links to that are
    missing) — what engine/fingerprint_witness.py needs to tell later, without reading the model, whether that
    hash can have moved. For many models, one :class:`Reader` per hold."""
    return Reader().model_hash_and_reads(database)
