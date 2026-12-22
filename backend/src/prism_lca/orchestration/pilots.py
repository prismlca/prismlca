"""The pilot wave: per family, a few products are built first, and the run stops until a person has seen them.

**Who is a pilot.** When a run is created, each family of its products that has not been released before
(``pilot_release``) gets up to ``pilots_per_family`` pilots (profile, 0–3; a new profile builds 1, a profile
without the field 2). The first is the product with the most complete data among those of the family's typical
size, since every follower learns from it; the second has complete data from the other end of the family's sizes
(where the family's questions differ most), then the next most complete. A product with the same ingredient list as a pilot
already chosen (its refill pack, its larger bottle) comes after the others: it would build the same recipe again. A product without a family has nothing to learn
from and is a pilot of its own. Every other product is a follower. With no pilot, the run starts in its series.

**The wave.** While a run is in its ``pilots`` phase it takes pilots only; once none is left to build, it
pauses for ``pilots`` (runs.take_next). A family's pilots are built one after another, in the order they were
chosen (their ``rank``): the first pilot of every family before any second, and a later one only once the earlier
ones of its family are no longer queued or being built (:func:`after_earlier_pilots`). It then finds the
knowledge entries they wrote in its briefing and its searches, instead of answering the family's questions a
second time beside them. It still builds its own model from its own data.

What the release shows (:func:`summary`) includes, once for the run, what the pilots' reviewers doubted about its
settings (setting_doubts.py). The release (:func:`release`) lets each family go or leaves it out — a family left
out has its followers cancelled, and a later run gives it new pilots — marks the pilots' knowledge entries as
seen, writes the family's playbook if one was given, and resumes the run in its series.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import (  # runs as a module: it imports this one
    cited_datasets,
    knowledge,
    runs,
    setting_doubts,
    store,
)
from prism_lca.orchestration.knowledge import PLAYBOOK_TOPIC
from prism_lca.orchestration.normalize import MEASURED_BASES, field_kind
from prism_lca.orchestration.profile_format import default_body

#: What a profile without ``pilots_per_family`` builds (a new profile says 1: profile_format.py).
DEFAULT_PILOTS = 2
#: How far from the family's median a size still counts as typical: half as large again, either way.
TYPICAL_FACTOR = 1.5
MAX_PILOTS = 3
#: The fields whose presence makes a product's data "complete" for choosing pilots.
COMPLETENESS = ("mass_net", "mass_gross", "volume", "area", "length", "count", "ingredients", "materials", "packaging",
                "description", "dimensions", "origin_country", "manufacturer", "brand")
NOT_RELEASED = "Its family was not released after the pilots; a later run builds it with new pilots."


def pilots_per_family(profile: dict) -> int:
    n = profile.get("pilots_per_family", DEFAULT_PILOTS)
    return n if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= MAX_PILOTS else DEFAULT_PILOTS


def released_families(conn: sqlite3.Connection, portfolio_id: str) -> set[str]:
    """Families whose followers may start without pilots: released before, or with an accepted model."""
    out = {r[0] for r in conn.execute("SELECT family_key FROM pilot_release WHERE portfolio_id = ?", (portfolio_id,))}
    out |= {r[0] for r in conn.execute(
        "SELECT DISTINCT p.family_key FROM binding b JOIN product p ON p.id = b.product_id "
        "WHERE p.portfolio_id = ? AND b.state = 'accepted' AND p.family_key IS NOT NULL", (portfolio_id,))}
    return out


def size_of(fields: dict) -> tuple[str, float] | None:
    """The product's size as one number of one kind: net mass in kg, else volume in l, else area in m², else length
    in m, else the declared count in its unit (sizes in different units are not compared), else the gross mass."""
    for name in (*(name for name, _ in MEASURED_BASES), "count", "mass_gross"):
        q = fields.get(name)
        if isinstance(q, dict) and isinstance(q.get("value"), int | float) and q["value"] > 0:
            kind = f"count:{str(q.get('unit') or '').casefold()}" if name == "count" else field_kind(name)
            return kind, float(q["value"])
    return None


def _complete(fields: dict) -> int:
    return sum(1 for f in COMPLETENESS if fields.get(f) not in (None, "", [], {}))


def _recipe(fields: dict) -> str | None:
    """The ingredient list in its order, compared without case and spacing (also around the commas and
    semicolons between ingredients); None when the data gives none."""
    value = fields.get("ingredients")
    if isinstance(value, list):
        value = ", ".join(str(v) for v in value)
    parts = (" ".join(p.split()) for p in re.split(r"[,;]", str(value or "").lower()))
    return ", ".join(p for p in parts if p) or None


def _repeats(member: dict, chosen: list[tuple[dict, str]]) -> bool:
    """Whether a pilot already chosen has the same, known ingredient list."""
    recipe = _recipe(member["fields"])
    return recipe is not None and any(_recipe(c["fields"]) == recipe for c, _ in chosen)


def _distance(a: tuple[str, float] | None, b: tuple[str, float] | None) -> float:
    if a is None or b is None or a[0] != b[0]:
        return 0.0
    return abs(math.log10(a[1] / b[1]))


def _sizes(members: list[dict]) -> tuple[str, list[float]] | None:
    """The sizes the run's products of a family declare, sorted, when all are of one kind (all masses, all volumes,
    all areas, all lengths, or all counted in one unit); None when they are of several kinds, or when none declares a
    size."""
    known = [s for m in members if (s := size_of(m["fields"]))]
    if not known or len({s[0] for s in known}) != 1:
        return None
    return known[0][0], sorted(s[1] for s in known)


def _median_size(members: list[dict]) -> tuple[str, float] | None:
    """The family's median size (the upper of the two middle sizes for an even count). Equally complete products are
    ranked by their distance to it, so the order is the same on every run."""
    sizes = _sizes(members)
    return (sizes[0], sizes[1][len(sizes[1]) // 2]) if sizes else None


def _typical(members: list[dict]) -> tuple[str, float] | None:
    """The middle the typical sizes are measured from: the median for an odd count, and halfway between the two
    middle sizes on the log scale for an even one, so that of two products neither is typical by position alone."""
    sizes = _sizes(members)
    if not sizes:
        return None
    kind, values = sizes
    middle = len(values) // 2
    return kind, values[middle] if len(values) % 2 else math.sqrt(values[middle - 1] * values[middle])


def _is_typical(size: tuple[str, float] | None, middle: tuple[str, float] | None) -> bool:
    """Whether a declared size is of the middle's kind and within :data:`TYPICAL_FACTOR` of it. An unknown size is
    never typical (:func:`_distance` would call it 0)."""
    if size is None or middle is None or size[0] != middle[0]:
        return False
    return _distance(size, middle) <= math.log10(TYPICAL_FACTOR) + 1e-9


def plan_roles(conn: sqlite3.Connection, portfolio_id: str, products: list[dict], profile: dict) -> dict[str, dict]:
    """Each product's role and why: ``products`` are ``{id, family, fields}`` in the run's order. A pilot also
    has its ``rank`` in its family, the order it is built in (1 for a pilot without a family)."""
    n = pilots_per_family(profile)
    released = released_families(conn, portfolio_id)
    out: dict[str, dict] = {}
    families: dict[str, list[dict]] = {}
    for p in products:
        if not p["family"]:
            out[p["id"]] = {"role": "pilot", "rank": 1} if n else {"role": "follower"}
            out[p["id"]]["reason"] = "It has no family, so nothing earlier settles anything for it."
        elif p["family"] in released or not n:
            why = ("Its family's pilots were released before." if p["family"] in released
                   else "The profile builds no pilots first.")
            out[p["id"]] = {"role": "follower", "reason": why}
        else:
            families.setdefault(p["family"], []).append(p)
    for members in families.values():
        median = _median_size(members)
        ranked = sorted(members, key=lambda m: (-_complete(m["fields"]), _distance(size_of(m["fields"]), median)))
        # The first pilot is what every follower learns from, so it is chosen among the products of typical size
        # (the most complete of them); only a family where none is typical takes the most complete of all.
        middle = _typical(members)
        usual = [m for m in ranked if _is_typical(size_of(m["fields"]), middle)]
        chosen: list[tuple[dict, str]] = []
        if usual:
            chosen.append((usual[0], "The most complete data among its family's typical sizes."))
        elif ranked:
            chosen.append((ranked[0], "The most complete data of its family."))
        others = [m for m in ranked if all(m is not c for c, _ in chosen)]
        rest = [m for m in others if not _repeats(m, chosen)] or others
        if n >= 2 and rest:
            first = size_of(chosen[0][0]["fields"])
            top = max(_complete(m["fields"]) for m in rest)
            pool = [m for m in rest if _complete(m["fields"]) >= top - 1]
            far = max(pool, key=lambda m: _distance(size_of(m["fields"]), first))
            if _distance(size_of(far["fields"]), first) > 0:
                chosen.append((far, "Complete data at the other end of its family's sizes."))
            else:
                chosen.append((rest[0], "The next most complete data of its family."))
        while len(chosen) < min(n, len(members)):
            left = [m for m in ranked if all(m is not c for c, _ in chosen)]
            fresh = [m for m in left if not _repeats(m, chosen)] or left
            chosen.append((fresh[0], "The next most complete data of its family."))
        picked = {id(c) for c, _ in chosen}
        for rank, (c, why) in enumerate(chosen, start=1):
            out[c["id"]] = {"role": "pilot", "reason": why, "rank": rank}
        for m in members:
            if id(m) not in picked:
                out[m["id"]] = {"role": "follower", "reason": "It follows its family's pilots."}
    return out


def preview(portfolio_id: str, product_ids: list[str], profile: dict | None) -> dict:
    """What a run over these products would do first: its pilots per family, and how many follow. Without
    ``profile``, the portfolio's current one: before its first revision, the profile a portfolio starts from,
    which the Profile tab shows and the first save keeps."""
    with store.reading() as conn:
        if conn is None:
            return {"pilots": [], "followers": 0, "pilots_per_family": DEFAULT_PILOTS}
        if profile is None:
            row = conn.execute("SELECT body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                               (portfolio_id,)).fetchone()
            profile = json.loads(row["body"]) if row else default_body([])
        rows = products_of(conn, portfolio_id, product_ids)
        roles = plan_roles(conn, portfolio_id, rows, profile)
    pilots = [{"product_id": r["id"], "product": r["fields"].get("name"), "family": r["family"],
               "reason": roles[r["id"]]["reason"]} for r in rows if roles[r["id"]]["role"] == "pilot"]
    followers = sum(1 for r in rows if roles[r["id"]]["role"] == "follower")
    return {"pilots": pilots, "followers": followers, "pilots_per_family": pilots_per_family(profile)}


def products_of(conn: sqlite3.Connection, portfolio_id: str, ids: list[str]) -> list[dict]:
    out = []
    for pid in dict.fromkeys(ids):
        row = conn.execute(
            "SELECT p.id, p.family_key, pr.normalized FROM product p JOIN product_revision pr "
            "ON pr.id = p.current_revision_id WHERE p.id = ? AND p.portfolio_id = ?", (pid, portfolio_id)
        ).fetchone()
        if row is not None:
            out.append({"id": row["id"], "family": row["family_key"], "fields": json.loads(row["normalized"])})
    return out


def assign(conn: sqlite3.Connection, run_id: str, portfolio_id: str, profile: dict) -> str:
    """Give the run's tasks their roles; answers the phase the run starts in."""
    tasks = conn.execute("SELECT id, product_id FROM task WHERE run_id = ? ORDER BY sort", (run_id,)).fetchall()
    rows = products_of(conn, portfolio_id, [t["product_id"] for t in tasks])
    roles = plan_roles(conn, portfolio_id, rows, profile)
    family = {r["id"]: r["family"] for r in rows}
    ranks: dict[str, list[tuple[int, str]]] = {}
    for t in tasks:
        role = roles.get(t["product_id"], {})
        if role.get("role") == "pilot" and family.get(t["product_id"]):
            ranks.setdefault(family[t["product_id"]], []).append((role["rank"], t["id"]))
    piloted = {family.get(t["product_id"]) or "" for t in tasks
               if roles.get(t["product_id"], {"role": "pilot"})["role"] == "pilot"}
    for t in tasks:
        role = roles.get(t["product_id"], {"role": "pilot", "reason": "", "rank": 1})
        plan = {"why": role["reason"], **({"rank": role["rank"]} if "rank" in role else {})}
        # A later pilot names the tasks of its family's earlier pilots, which it waits for (after_earlier_pilots);
        # a follower says whether the pilot wave may take it (IN_WAVE).
        earlier = [i for r, i in ranks.get(family.get(t["product_id"]) or "", []) if r < role.get("rank", 1)]
        if role["role"] == "pilot" and earlier:
            plan["after"] = earlier
        if role["role"] == "follower":
            plan["wave"] = (family.get(t["product_id"]) or "") not in piloted
        conn.execute("UPDATE task SET role = ?, family_key = ?, plan = ? WHERE id = ?",
                     (role["role"], family.get(t["product_id"]), json.dumps(plan), t["id"]))
    phase = "pilots" if any(r["role"] == "pilot" for r in roles.values()) else "series"
    conn.execute("UPDATE run SET phase = ? WHERE id = ?", (phase, run_id))
    return phase


#: The family of the pilot that wrote a knowledge entry — its scope may name another family, or none; ``''``
#: for a pilot without a family. Over ``knowledge``.
AUTHOR_FAMILY = ("COALESCE((SELECT COALESCE(a.family_key, '') FROM task a WHERE a.id = knowledge.author_task_id), "
                 "knowledge.family_key, '')")
#: A task the pilot wave may take: a pilot, or a follower whose family builds no pilot in this run (released
#: before, or with an accepted model) and so waits for no release. A follower carries the answer in its plan
#: (``wave``, set with the roles), so a run of thousands need not look through its pilots for every follower; one
#: of a run created before that is looked up. Over ``task t``.
IN_WAVE = ("(COALESCE(t.role, 'pilot') = 'pilot' OR COALESCE(json_extract(t.plan, '$.wave'), NOT EXISTS ("
           "SELECT 1 FROM task p WHERE p.run_id = t.run_id AND COALESCE(p.role, 'pilot') = 'pilot' "
           "AND COALESCE(p.family_key, '') = COALESCE(t.family_key, ''))))")


#: The order the wave takes its tasks in: pilots before followers, a family's first pilots before its later ones,
#: then the run's order. It leaves the followers' order among themselves open (task_order.py). Over ``task t``.
WAVE_ORDER = ("COALESCE(t.role, 'pilot') = 'pilot' DESC, COALESCE(json_extract(t.plan, '$.rank'), 1), "
              "CASE WHEN COALESCE(t.role, 'pilot') = 'pilot' THEN t.sort END")


def after_earlier_pilots() -> str:
    """SQL over ``task t``: whether the task may start now as far as its family's pilots go. A pilot that has not
    started yet waits while a pilot of its family chosen before it (its plan's ``after``, the tasks of the lower
    ranks) is queued or being built; once that one has ended, however it ended, or stands stopped on its own, the
    next goes on without it. A pilot that started before (sent back to the queue by a failed check or an answered
    decision), a first pilot and a task of a run created before ranks have no ``after`` and never wait. The
    earlier pilots are looked up by their ids, so the check costs the same however large the run.

    It cannot stall a run or end it early: a waiting pilot always has an earlier one that is queued — and the
    earliest of those waits for nothing — or one that is being built, and the run is busy."""
    states = ", ".join(f"'{s}'" for s in ("queued", *runs.ACTIVE))
    return ("NOT (json_extract(t.plan, '$.after') IS NOT NULL AND COALESCE(t.role, 'pilot') = 'pilot' "
            "AND json_extract(t.plan, '$.start') IS NULL AND EXISTS ("
            "SELECT 1 FROM json_each(t.plan, '$.after') a JOIN task e ON e.id = a.value "
            f"WHERE e.state IN ({states})))")


def wave_open(conn: sqlite3.Connection, run_id: str) -> bool:
    """Whether a pilot of the run is still to be built: queued, in hand, or stopped on its own."""
    marks = ",".join("?" * (len(runs.ACTIVE) + 2))
    return conn.execute(
        f"SELECT 1 FROM task WHERE run_id = ? AND COALESCE(role, 'pilot') = 'pilot' AND state IN ({marks}) LIMIT 1",
        (run_id, *runs.ACTIVE, "queued", "interrupted"),
    ).fetchone() is not None


def waiting_for_release(conn: sqlite3.Connection, run_id: str) -> bool:
    row = conn.execute("SELECT phase FROM run WHERE id = ?", (run_id,)).fetchone()
    if row is None or row["phase"] != "pilots" or wave_open(conn, run_id):
        return False
    return conn.execute(
        f"SELECT 1 FROM task t WHERE t.run_id = ? AND t.role = 'follower' AND t.state IN ('queued','interrupted') "
        f"AND NOT {IN_WAVE} LIMIT 1", (run_id,),
    ).fetchone() is not None


# -- what the release shows ----------------------------------------------------------------------------
def summary(run_id: str) -> dict:
    """The run's pilots per family with their models, costs and finishes, the knowledge they wrote, and the
    followers that wait — what a person sees before releasing a family."""
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found",
                             status_code=404)
        run = conn.execute("SELECT * FROM run WHERE id = ?", (run_id,)).fetchone()
        if run is None:
            raise PrismError("No run with this id in this workspace.", code="orchestration_not_found", status_code=404)
        families: dict[str, dict] = {}

        def fam(key: str | None) -> dict:
            k = key or ""
            return families.setdefault(k, {"family": key, "pilots": [], "followers": 0, "knowledge": [],
                                           "released": False})

        for t in conn.execute(
            "SELECT t.*, b.database, b.state AS binding_state, json_extract(pr.normalized, '$.name') AS product "
            "FROM task t LEFT JOIN binding b ON b.id = t.binding_id "
            "LEFT JOIN product_revision pr ON pr.id = t.product_revision_id WHERE t.run_id = ? ORDER BY t.sort",
            (run_id,),
        ):
            f = fam(t["family_key"])
            if (t["role"] or "pilot") == "pilot":
                last = conn.execute("SELECT finish, finish_status FROM attempt WHERE task_id = ? AND finish IS NOT "
                                    "NULL ORDER BY n DESC LIMIT 1", (t["id"],)).fetchone()
                finish = json.loads(last["finish"]) if last else {}
                # The worker's own requests, for the forecast to price them again under the followers' model.
                requests = [dict(r) for r in conn.execute(
                    "SELECT model, prompt, cached, completion, cost_usd FROM ledger WHERE task_id = ? AND leg = "
                    "'main' ORDER BY at", (t["id"],))]
                models = sorted({r["model"] for r in requests})
                f["pilots"].append({
                    "task_id": t["id"], "product_id": t["product_id"], "product": t["product"], "state": t["state"],
                    "result": t["result"], "note": t["note"], "database": t["database"], "chat_id": t["chat_id"],
                    "binding_state": t["binding_state"], "cost_usd": t["cost_usd"], "models": models,
                    "main_requests": requests,
                    "reason": (json.loads(t["plan"] or "{}")).get("why"),
                    "finish_status": last["finish_status"] if last else None,
                    "self_score": finish.get("self_score"), "summary": finish.get("summary"),
                })
            elif t["state"] in ("queued", "interrupted"):
                f["followers"] += 1
        # An entry belongs to the family of the pilot that wrote it, whatever scope the pilot gave it: its family
        # is the one released with it.
        for r in conn.execute(f"SELECT *, {AUTHOR_FAMILY} AS pilot_family FROM knowledge WHERE run_id = ? AND "
                              "author_role = 'pilot' ORDER BY id", (run_id,)):
            fam(r["pilot_family"] or None)["knowledge"].append(knowledge.entry_of(r))
        cited_datasets.with_names(conn, [e for f in families.values() for e in f["knowledge"]])
        for r in conn.execute("SELECT family_key FROM pilot_release WHERE run_id = ?", (run_id,)):
            fam(r[0])["released"] = True
        out = [f for f in families.values() if f["pilots"]]
        # What the pilots' reviewers doubted about the run's settings, once for the run (setting_doubts.py).
        doubts = setting_doubts.collect([{**p, "family": f["family"]} for f in out for p in f["pilots"]])
        _with_references(conn, run["portfolio_id"], out)
        profile = conn.execute("SELECT body FROM profile_revision WHERE id = ?",
                               (run["profile_revision_id"],)).fetchone()
        # The models the run was started under, for the forecast: not the profile as it reads now.
        roles = (json.loads(profile["body"]) if profile else {}).get("roles") or {}
        return {"run_id": run_id, "phase": run["phase"], "state": run["state"], "roles": roles,
                "waiting_for_release": waiting_for_release(conn, run_id), "spent_usd": run["spent_usd"],
                "families": sorted(out, key=lambda f: (f["family"] is None, f["family"] or "")),
                "setting_doubts": doubts}


# -- the release -----------------------------------------------------------------------------------------
def release(run_id: str, decisions: list[dict], by: str = "you") -> dict:
    """Release the families a person lets go, leave the others out, and resume the run in its series.

    ``decisions``: ``{family, release, playbook?}`` per family that waits; a family not named is released.
    """
    with store.writing() as conn:
        run = conn.execute("SELECT * FROM run WHERE id = ?", (run_id,)).fetchone()
        if run is None:
            raise PrismError("No run with this id in this workspace.", code="orchestration_not_found", status_code=404)
        if run["phase"] != "pilots":
            raise PrismError("This run has no pilots waiting for a release.", code="run_state", status_code=409)
        if wave_open(conn, run_id):
            raise PrismError("Some pilots are still to be built: resume the run, and release once they are done.",
                             code="run_pilots_open", status_code=409)
        if run["state"] not in ("interrupted",):
            raise PrismError(f"The run is {run['state']}; only a run that waits can be released.", code="run_state",
                             status_code=409)
        said = {(d.get("family") or ""): d for d in decisions}
        # Only families with pilots in this run wait for a release; the others' followers worked in the wave.
        families = {r[0] or "" for r in conn.execute(
            "SELECT DISTINCT family_key FROM task WHERE run_id = ? AND COALESCE(role, 'pilot') = 'pilot'", (run_id,))}
        now, released, left_out = now_iso(), [], []
        for key in sorted(families):
            d = said.get(key, {})
            if d.get("release", True) is False:
                left_out.append(key)
                conn.execute(
                    "UPDATE task SET state = 'cancelled', note = ?, updated_at = ? WHERE run_id = ? AND role = "
                    "'follower' AND COALESCE(family_key, '') = ? AND state IN ('queued','interrupted')",
                    (NOT_RELEASED, now, run_id, key),
                )
                continue
            released.append(key)
            if key:
                conn.execute("INSERT OR IGNORE INTO pilot_release (portfolio_id, family_key, run_id, released_at, "
                             "released_by) VALUES (?, ?, ?, ?, ?)", (run["portfolio_id"], key, run_id, now, by))
            conn.execute(f"UPDATE knowledge SET seen_at = ? WHERE run_id = ? AND author_role = 'pilot' AND seen_at IS "
                         f"NULL AND {AUTHOR_FAMILY} = ?", (now, run_id, key))
            if key and str(d.get("playbook") or "").strip():
                _playbook(conn, run["portfolio_id"], key, str(d["playbook"]).strip(), run_id, by)
        conn.execute("UPDATE run SET phase = 'series', state = 'running', pause_rule = NULL, note = NULL, "
                     "updated_at = ? WHERE id = ?", (now, run_id))
        conn.execute("UPDATE task SET state = 'queued', updated_at = ? WHERE run_id = ? AND state = 'interrupted'",
                     (now, run_id))
        runs.event(conn, run_id, None, "released", {"released": released, "left_out": left_out})
        runs.event(conn, run_id, None, "running", None)
    return {**runs.get_run(run_id), "released": released, "left_out": left_out}


def _playbook(conn: sqlite3.Connection, portfolio_id: str, family: str, text: str, run_id: str, by: str) -> None:
    """The family's playbook as its knowledge entry: written the first time, a new version after that."""
    author = {"kind": "person", "role": "person", "label": by, "run_id": run_id}
    raw: dict[str, Any] = {"topic": PLAYBOOK_TOPIC, "statement": text[:knowledge.MAX_TEXT], "estimated": False,
                           "basis": "Drawn from the family's pilots at their release, and read by a person.",
                           "scope": {"family": family}}
    sig = f"{knowledge.norm(PLAYBOOK_TOPIC)}@{knowledge.scope_sig(knowledge.clean_scope(raw['scope'], family))}"
    row = conn.execute("SELECT id, version FROM knowledge WHERE portfolio_id = ? AND state = 'active' AND topic_sig = ?",
                       (portfolio_id, sig)).fetchone()
    if row is not None:
        knowledge.replace(conn, row["id"], row["version"], raw, "the pilots of a later run were released", author)
    else:
        knowledge.write(conn, portfolio_id, raw, author, default_family=family, distinct_from=[
            r[0] for r in conn.execute("SELECT id FROM knowledge WHERE portfolio_id = ? AND state = 'active'",
                                       (portfolio_id,))])


def _with_references(conn: sqlite3.Connection, portfolio_id: str, families: list[dict]) -> None:
    """Each pilot's built result per kg, l, m², m or counted unit beside its reference values — the family's literature
    range, the product's supplier value, the family's anchors — as the review measures them (reference_check.py).
    Shown before a person releases the family; nothing here holds it back."""
    from prism_lca.orchestration import review

    ev = review.evaluate(conn, portfolio_id)
    by_product = {e["product_id"]: e for e in ev["entries"]}
    for f in families:
        rng = ev["refs"]["ranges"].get(f["family"]) if f["family"] else None
        f["literature"] = {"ranges": rng["ranges"], "created_at": rng["created_at"]} if rng else None
        f["anchor_hint"] = ev["family_hints"].get(f["family"]) if f["family"] else None
        for p in f["pilots"]:
            e = by_product.get(p["product_id"]) or {}
            p["built"] = {"per_quantity": e.get("per_quantity"), "lead_result": e.get("lead_result"),
                          "checks": e.get("reference_check")} if e.get("kind") == "published" else None
