"""The pilot wave: per family, a few products are built first, and the rest of it only once the family is released.

**Who is a pilot.** When a run is created, each family of its products that has not been released before
(``pilot_release``) gets up to ``pilots_per_family`` pilots (profile, 0–3; a new profile builds 1, a profile
without the field 2). The first is the product with the most complete data among those of the family's typical
size, since every follower learns from it. Where the product list gave sales figures (confidential.py), it is
the best-selling one of them whose data are nearly as complete (best_seller.py): the family's best-known product, and
the one its volume rests on. One that makes up at least two thirds of what its family sells in the run is the first
pilot whatever its size. The second has complete data from the other end of the family's sizes
(where the family's questions differ most), then the next most complete. A product with the same ingredient list as a pilot
already chosen (its refill pack, its larger bottle) comes after the others: it would build the same recipe again. A product without a family has nothing to learn
from and is a pilot of its own. Every other product is a follower. With no pilot, the run starts in its series.
Before the start, a person may choose a family's pilots instead (pilot_choice.py).

**The wave.** While a run is in its ``pilots`` phase it takes pilots, and followers only of families that wait for no
release; once nothing of that is left, it pauses for ``pilots`` (runs.take_next). Who releases a family, a person or
the run itself, is in pilot_release.py. A family's pilots are built one after another, in the order they were
chosen (their ``rank``): the first pilot of every family before any second, and a later one only once the earlier
ones of its family are no longer queued or being built (:func:`after_earlier_pilots`). It then finds the
knowledge entries they wrote in its briefing and its searches, instead of answering the family's questions a
second time beside them. It still builds its own model from its own data.

What the release shows (:func:`summary`) includes, once for the run, what the pilots' reviewers doubted about its
settings (setting_doubts.py), and per family who released it, or why it waits.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3

from prism_lca.errors import PrismError
from prism_lca.orchestration import (  # runs as a module: it imports this one
    best_seller,
    cited_datasets,
    confidential,
    entry_objections,
    knowledge,
    pilot_choice,
    pilot_release,
    pilot_revision,
    runs,
    setting_doubts,
    store,
)
from prism_lca.orchestration.normalize import MEASURED_BASES, field_kind
from prism_lca.orchestration.pilot_choice import MAX_PILOTS
from prism_lca.orchestration.profile_format import default_body

#: What a profile without ``pilots_per_family`` builds (a new profile says 1: profile_format.py).
DEFAULT_PILOTS = 2
#: How far from the family's median a size still counts as typical: half as large again, either way.
TYPICAL_FACTOR = 1.5
#: The fields whose presence makes a product's data "complete" for choosing pilots.
COMPLETENESS = ("mass_net", "mass_gross", "volume", "area", "length", "count", "ingredients", "materials", "packaging",
                "description", "dimensions", "origin_country", "manufacturer", "brand")


def pilots_per_family(profile: dict) -> int:
    n = profile.get("pilots_per_family", DEFAULT_PILOTS)
    return n if isinstance(n, int) and not isinstance(n, bool) and 0 <= n <= MAX_PILOTS else DEFAULT_PILOTS


def released_families(conn: sqlite3.Connection, portfolio_id: str, automatic: bool) -> set[str]:
    """Families whose followers may start without pilots: released before, or with an accepted model. A release no
    person made counts only for a run that releases its families itself (``automatic``): one that waits for a person
    would otherwise build followers from pilots nobody has looked at."""
    out = {r[0] for r in conn.execute(
        "SELECT family_key FROM pilot_release WHERE portfolio_id = ? AND (? OR released_by != ?)",
        (portfolio_id, automatic, pilot_release.AUTO))}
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
    has its ``rank`` in its family, the order it is built in (1 for a pilot without a family). The figures the best
    seller is chosen by never leave this function: a reason names the figure, not its value."""
    n = pilots_per_family(profile)
    released = released_families(conn, portfolio_id, _automatic(profile))
    out: dict[str, dict] = {}
    families: dict[str, list[dict]] = {}
    figures = confidential.sales(conn, portfolio_id) if conn is not None and n else {}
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
        among = usual or ranked
        full = max(_complete(m["fields"]) for m in among)
        by = best_seller.figure_of(profile)
        seller = best_seller.best([m for m in among if _complete(m["fields"]) >= full - 1], figures, by)
        main = best_seller.carries(members, figures, by)
        if main and (seller is None or main[0] is not seller[0]) and _complete(main[0]["fields"]) >= full - 1:
            chosen.append((main[0], "The product that makes up most of what its family sells, by "
                                    f"{best_seller.WORDS[main[1]]}, whatever its size."))
        elif seller:
            where = "among its family's typical sizes" if usual else "of its family"
            chosen.append((seller[0], f"The best-selling product {where} with complete data, by "
                                      f"{best_seller.WORDS[seller[1]]}."))
        elif usual:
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
                out[m["id"]] = {"role": "follower", "reason": pilot_choice.FOLLOWS}
    return out


def _automatic(profile: dict) -> bool:
    return profile.get("pilot_release") == "automatic"


def preview(portfolio_id: str, product_ids: list[str], profile: dict | None, choice: list[dict] | None = None) -> dict:
    """What a run over these products would do first: its pilots per family, and how many follow, with the pilots a
    person chose (``choice``, pilot_choice.py) in place of the suggested ones. ``left_out`` counts the products a run
    would not take (runs.why_left_out), and ``families`` are those whose pilots can be chosen. Without ``profile``, the portfolio's current one: before its first revision, the profile a portfolio starts from,
    which the Profile tab shows and the first save keeps."""
    with store.reading() as conn:
        if conn is None:
            return {"pilots": [], "followers": 0, "pilots_per_family": DEFAULT_PILOTS, "pilot_release": "manual",
                    "left_out": 0, "families": [], "max_pilots": MAX_PILOTS}
        if profile is None:
            row = conn.execute("SELECT body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                               (portfolio_id,)).fetchone()
            profile = json.loads(row["body"]) if row else default_body([])
        wanted = list(dict.fromkeys(product_ids))
        rows = products_of(conn, portfolio_id,
                           [i for i in wanted if runs.why_left_out(conn, portfolio_id, i) is None])
        suggested = plan_roles(conn, portfolio_id, rows, profile)
        released = released_families(conn, portfolio_id, _automatic(profile))
        roles = pilot_choice.apply(suggested, rows, choice or [], released)
    pilots = [{"product_id": r["id"], "product": r["fields"].get("name"), "family": r["family"],
               "reason": roles[r["id"]]["reason"]}
              for r in pilot_choice.in_order(roles, rows)]
    followers = sum(1 for r in rows if roles[r["id"]]["role"] == "follower")
    return {"pilots": pilots, "followers": followers, "pilots_per_family": pilots_per_family(profile),
            "pilot_release": profile.get("pilot_release") or "manual", "left_out": len(wanted) - len(rows),
            "families": pilot_choice.families(suggested, rows, released), "max_pilots": MAX_PILOTS}


def products_of(conn: sqlite3.Connection, portfolio_id: str, ids: list[str]) -> list[dict]:
    out = []
    for pid in dict.fromkeys(ids):
        row = conn.execute(
            "SELECT p.id, p.external_key, p.family_key, pr.normalized FROM product p JOIN product_revision pr "
            "ON pr.id = p.current_revision_id WHERE p.id = ? AND p.portfolio_id = ?", (pid, portfolio_id)
        ).fetchone()
        if row is not None:
            out.append({"id": row["id"], "key": row["external_key"], "family": row["family_key"],
                        "fields": json.loads(row["normalized"])})
    return out


def assign(conn: sqlite3.Connection, run_id: str, portfolio_id: str, profile: dict, choice: list[dict],
           shown: dict | None = None) -> str:
    """Give the run's tasks their roles, with the pilots a person chose (``choice``) in place of the suggested ones;
    answers the phase the run starts in. ``shown`` is what the start dialog said (pilot_choice.check_shown)."""
    tasks = conn.execute("SELECT id, product_id FROM task WHERE run_id = ? ORDER BY sort", (run_id,)).fetchall()
    rows = products_of(conn, portfolio_id, [t["product_id"] for t in tasks])
    roles = pilot_choice.apply(plan_roles(conn, portfolio_id, rows, profile), rows, choice,
                               released_families(conn, portfolio_id, _automatic(profile)))
    if shown is not None:
        pilot_choice.check_shown(roles, rows, shown)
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
    next goes on without it. Pilots of a family sent back together are revised in that order too, so that they do not
    correct the same knowledge entry beside each other. Any other pilot that started before (sent back to the queue by
    a failed check or an answered decision), a first pilot and a task of a run created before ranks have no ``after``
    and never wait. The earlier pilots are looked up by their ids, so the check costs the same however large the run.

    It cannot stall a run or end it early: a waiting pilot always has an earlier one that is queued — and the
    earliest of those waits for nothing — or one that is being built, and the run is busy."""
    states = ", ".join(f"'{s}'" for s in ("queued", *runs.ACTIVE))
    return ("NOT (json_extract(t.plan, '$.after') IS NOT NULL AND COALESCE(t.role, 'pilot') = 'pilot' "
            "AND (json_extract(t.plan, '$.start') IS NULL OR json_extract(t.plan, '$.revisions') IS NOT NULL) "
            "AND EXISTS ("
            "SELECT 1 FROM json_each(t.plan, '$.after') a JOIN task e ON e.id = a.value "
            f"WHERE e.state IN ({states})))")


def wave_open(conn: sqlite3.Connection, run_id: str) -> bool:
    """Whether a pilot of the run is still to be built: queued, in hand, or stopped on its own."""
    marks = ",".join("?" * (len(runs.ACTIVE) + 2))
    return conn.execute(
        f"SELECT 1 FROM task WHERE run_id = ? AND COALESCE(role, 'pilot') = 'pilot' AND state IN ({marks}) LIMIT 1",
        (run_id, *runs.ACTIVE, "queued", "interrupted"),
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
                                           "released": False, "released_by": None, "standing": None, "reasons": []})

        for t in conn.execute(
            "SELECT t.*, b.database, b.state AS binding_state, json_extract(pr.normalized, '$.name') AS product "
            "FROM task t LEFT JOIN binding b ON b.id = t.binding_id "
            "LEFT JOIN product_revision pr ON pr.id = t.product_revision_id WHERE t.run_id = ? ORDER BY t.sort",
            (run_id,),
        ):
            f = fam(t["family_key"])
            if (t["role"] or "pilot") == "pilot":
                sent = pilot_revision.of_plan(t["plan"])
                last = conn.execute("SELECT finish, finish_status FROM attempt WHERE task_id = ? AND finish IS NOT "
                                    "NULL ORDER BY n DESC LIMIT 1", (t["id"],)).fetchone()
                finish = json.loads(last["finish"]) if last else {}
                # The worker's own requests that built the model, for the forecast to price them again under the
                # followers' model: what a revision added says nothing about a follower's cost.
                requests = [dict(r) for r in conn.execute(
                    "SELECT l.model, l.prompt, l.cached, l.completion, l.cost_usd FROM ledger l LEFT JOIN attempt a "
                    "ON a.id = l.attempt_id WHERE l.task_id = :task AND l.leg = 'main' AND (:built IS NULL OR "
                    "a.n <= :built) ORDER BY l.at", {"task": t["id"], "built": sent[0]["after"] if sent else None})]
                models = sorted({r["model"] for r in requests})
                f["pilots"].append({
                    "task_id": t["id"], "product_id": t["product_id"], "product": t["product"], "state": t["state"],
                    "result": t["result"], "note": t["note"], "database": t["database"], "chat_id": t["chat_id"],
                    "binding_state": t["binding_state"], "cost_usd": t["cost_usd"], "models": models,
                    "main_requests": requests, "built_cost_usd": sent[0]["spent"] if sent else t["cost_usd"],
                    "revise": pilot_revision.offer(conn, t),
                    "reason": (json.loads(t["plan"] or "{}")).get("why"),
                    "finish_status": last["finish_status"] if last else None,
                    "self_score": finish.get("self_score"), "summary": finish.get("summary"),
                    "concerns": finish.get("concerns"),
                })
            elif t["state"] in ("queued", "interrupted"):
                f["followers"] += 1
        # An entry belongs to the family of the pilot that wrote it, whatever scope the pilot gave it: its family
        # is the one released with it.
        for r in conn.execute(f"SELECT *, {knowledge.AUTHOR_FAMILY} AS pilot_family FROM knowledge WHERE run_id = ? AND "
                              "author_role = 'pilot' ORDER BY id", (run_id,)):
            fam(r["pilot_family"] or None)["knowledge"].append(knowledge.entry_of(r))
        written = [e for f in families.values() for e in f["knowledge"]]
        cited_datasets.with_names(conn, written)
        entry_objections.attach(conn, run["portfolio_id"], written)
        for r in conn.execute("SELECT family_key, released_by FROM pilot_release WHERE run_id = ?", (run_id,)):
            fam(r[0]).update(released=True, released_by=r[1])
        for key, f in pilot_release.undecided(conn, run_id).items():
            fam(key).update(standing=f["standing"], reasons=f["reasons"])
        for key in pilot_release.left_out(conn, run_id):
            fam(key)["standing"] = "left_out"
        out = [f for f in families.values() if f["pilots"]]
        # What the pilots' reviewers doubted about the run's settings, once for the run (setting_doubts.py).
        doubts = setting_doubts.collect([{**p, "family": f["family"]} for f in out for p in f["pilots"]])
        _with_references(conn, run["portfolio_id"], out)
        profile = conn.execute("SELECT body FROM profile_revision WHERE id = ?",
                               (run["profile_revision_id"],)).fetchone()
        # The models the run was started under, for the forecast: not the profile as it reads now.
        roles = (json.loads(profile["body"]) if profile else {}).get("roles") or {}
        return {"run_id": run_id, "phase": run["phase"], "state": run["state"], "roles": roles,
                "waiting_for_release": pilot_release.waiting_for_release(conn, run_id),
                "automatic": pilot_release.automatic(conn, run_id), "spent_usd": run["spent_usd"],
                "families": sorted(out, key=lambda f: (f["family"] is None, f["family"] or "")),
                "setting_doubts": doubts}


def _with_references(conn: sqlite3.Connection, portfolio_id: str, families: list[dict]) -> None:
    """Each pilot's built result per kg, l, m², m or counted unit beside its reference values — the family's literature
    range, the product's supplier value, the family's anchors — as the review measures them (reference_check.py).
    Shown before a person releases the family, with the blocking findings its last AI review left open; nothing here
    holds it back."""
    from prism_lca.orchestration import review

    ev = review.evaluate(conn, portfolio_id)
    by_product = {e["product_id"]: e for e in ev["entries"]}
    for f in families:
        rng = ev["refs"]["ranges"].get(f["family"]) if f["family"] else None
        f["literature"] = {"ranges": rng["ranges"], "created_at": rng["created_at"]} if rng else None
        f["anchor_hint"] = ev["family_hints"].get(f["family"]) if f["family"] else None
        for p in f["pilots"]:
            e = by_product.get(p["product_id"]) or {}
            p["built"] = {"per_quantity": e.get("per_quantity"), "quantity_doubt": e.get("quantity_doubt"), "lead_result": e.get("lead_result"),
                          "checks": e.get("reference_check")} if e.get("kind") == "published" else None
            p["blocking"] = [x["finding"] for x in (e.get("signals") or {}).get("review", {}).get("open") or []
                             if x.get("grade") == "blocking"]
