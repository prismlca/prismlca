"""Which families of a run's pilot wave go on: released by a person, or by the run itself.

**By hand** (the profile's ``pilot_release`` is "manual", also where a revision lacks it): the wave ends, the run
waits, and a person releases each family or leaves it out.

**Automatically**: a family is released as soon as all its pilots of the run are built and checked
(:func:`settle`, asked each time the run takes its next product, in the same transaction). What the pilots'
reviewers found holds nothing back; the run board names it. A family with a pilot that did not end well — failed,
put off, waiting for a decision, taken over, its model outdated or gone — waits for a person with that reason. So does
one whose pilot a person should see first (:func:`_extreme`): its worker hardly trusts it, its result is far off a
reference value, or the person sent it back with a note (pilot_revision.py). A model a person accepted holds nothing. The rest of the run goes on without it. Nothing hooks into the many ways a pilot can end: the standing of a family
(:func:`undecided`) is read from the records each time, so a pilot built anew or a question answered later releases
its family by itself.

A release is a ``pilot_release`` row, with who released it, and lets the family's followers into the wave (their
plan's ``wave``, pilots.py ``IN_WAVE``). A family left out has its followers cancelled and stays out for the run
(``left_out`` in the run's settings). The run's phase turns to its series once no pilot is left to build and no
family waits. Only a person's release marks the pilots' knowledge entries as seen.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import (  # runs as a module: it imports this one
    knowledge,
    pilot_revision,
    pilots,
    runs,
    store,
)

#: Who released a family the run let go by itself (``pilot_release.released_by``).
AUTO = "auto"
#: Why a pilot holds its family, by its task's state; one that ended well is judged by its model.
HELD_BY_STATE = {
    "failed": "its model could not be built",
    "needs_attention": "its checks did not pass",
    "waiting_for_decision": "it waits for a decision",
    "taken_over": "a person took it over",
    "cancelled": "it was cancelled",
}
HELD_BY_MODEL = {"stale": "its model is outdated", "deleted": "its model was deleted"}
#: A pilot whose worker gives its own model this or less (of 100) keeps its family waiting. Set low on purpose: a net
#: for models that are placeholders. A model of a known product with estimated amounts scores 45 and more.
HARDLY_TRUSTED = 30
MAX_REASON = 300
#: Why a run waits once its pilots are built, and why one that releases its families itself does.
PILOTS_NOTE = "The pilots are built. Look at them and release their families; the followers start then."
HELD_NOTE = ("The rest is built. What is left are followers of families the run did not release itself: look at their "
             "pilots, and release the families or leave them out.")
#: What a message calls the products without a family.
NO_FAMILY = "Products without a family"
NOT_RELEASED = "Its family was not released after the pilots; a later run builds it with new pilots."


def automatic(conn: sqlite3.Connection, run_id: str) -> bool:
    """Whether the run releases its families itself, by the profile it was started under."""
    row = conn.execute("SELECT json_extract(p.body, '$.pilot_release') FROM run r JOIN profile_revision p "
                       "ON p.id = r.profile_revision_id WHERE r.id = ?", (run_id,)).fetchone()
    return bool(row) and row[0] == "automatic"


def note(conn: sqlite3.Connection, run_id: str) -> str:
    """Why a run waits whose families are all that is left (:func:`waiting_for_release`)."""
    return HELD_NOTE if automatic(conn, run_id) else PILOTS_NOTE


def left_out(conn: sqlite3.Connection, run_id: str) -> set[str]:
    row = conn.execute("SELECT json_extract(settings, '$.left_out') FROM run WHERE id = ?", (run_id,)).fetchone()
    return set(json.loads(row[0])) if row and row[0] else set()


def _followers(conn: sqlite3.Connection, run_id: str) -> dict[str, int]:
    """Per family, the followers that wait for its release."""
    return {r["family"]: r["n"] for r in conn.execute(
        "SELECT COALESCE(t.family_key, '') AS family, COUNT(*) AS n FROM task t WHERE t.run_id = ? "
        f"AND t.role = 'follower' AND t.state IN ('queued','interrupted') AND NOT {pilots.IN_WAVE} GROUP BY 1",
        (run_id,))}


def _held(pilot: sqlite3.Row) -> str | None:
    """Why this pilot, which is no longer being built, keeps its family waiting; None when it ended well."""
    if pilot["state"] != "finished":
        return HELD_BY_STATE.get(pilot["state"], "it did not end")
    if pilot["result"] != "done":
        return "it was put off"
    if pilot["model_state"] not in ("needs_review", "accepted"):
        return HELD_BY_MODEL.get(pilot["model_state"], "it has no finished model")
    return None


def _extreme(conn: sqlite3.Connection, run_id: str, pilots_: list[sqlite3.Row]) -> dict[str, str]:
    """Of pilots that ended well, by task, those a person should see before anything is copied from them."""
    from prism_lca.orchestration import review  # it imports this module

    unseen = [p for p in pilots_ if p["model_state"] != "accepted"]
    if not unseen:
        return {}
    sent_back = {p["id"] for p in unseen if pilot_revision.to_be_seen(p["plan"])}
    portfolio_id = conn.execute("SELECT portfolio_id FROM run WHERE id = ?", (run_id,)).fetchone()[0]
    off = review.far_off_references(conn, portfolio_id, [p["product_id"] for p in unseen])
    out = {}
    for p in unseen:
        why = [pilot_revision.TO_BE_SEEN] if p["id"] in sent_back else []
        why += [off[p["product_id"]]] if p["product_id"] in off else []
        if p["self_score"] is not None and p["self_score"] <= HARDLY_TRUSTED:
            # An attempt from before workers named concerns gave one sentence on its score instead.
            said = " ".join(" ".join(json.loads(p["concerns"] or "[]") or [str(p["self_reason"] or "")]).split())
            why.append(f"its own score is only {p['self_score']} of 100" + (f": {said[:MAX_REASON]}" if said else ""))
        if why:
            out[p["id"]] = "; ".join(why)
    return out


def undecided(conn: sqlite3.Connection, run_id: str) -> dict[str, dict]:
    """The families with pilots in the run that are neither released nor left out (``''``: the products without a
    family), each with its ``standing`` — ``open`` while a pilot is still to be built or revised, ``ready`` when
    all ended well (and none is one a person should see first, in a run that releases its families itself), ``held``
    otherwise, with ``reasons`` per pilot — and how many ``followers`` wait for it.

    A pilot reported to belong to another family, or cancelled, is not judged while the family has another one."""
    from prism_lca.orchestration.decisions import (
        FAMILY_REPORT,  # it imports runs, which imports this module
    )

    out = left_out(conn, run_id)
    families: dict[str, list[sqlite3.Row]] = {}
    for r in conn.execute(
        "SELECT t.id, t.product_id, t.state, t.result, t.plan, COALESCE(t.family_key, '') AS family, "
        "b.state AS model_state, "
        "json_extract(pr.normalized, '$.name') AS product, "
        "json_extract(a.finish, '$.self_score') AS self_score, json_extract(a.finish, '$.self_reason') AS self_reason, "
        "json_extract(a.finish, '$.concerns') AS concerns, "
        "EXISTS (SELECT 1 FROM decision_need d WHERE d.task_id = t.id AND d.state = 'open' AND "
        "json_extract(d.body, '$.kind') = ?) AS elsewhere "
        "FROM task t LEFT JOIN binding b ON b.id = t.binding_id LEFT JOIN attempt a ON a.id = b.attempt_id "
        "LEFT JOIN product_revision pr ON pr.id = t.product_revision_id "
        "WHERE t.run_id = ? AND COALESCE(t.role, 'pilot') = 'pilot' AND NOT EXISTS (SELECT 1 FROM pilot_release x "
        "WHERE x.run_id = t.run_id AND x.family_key = COALESCE(t.family_key, '')) ORDER BY t.sort",
        (FAMILY_REPORT, run_id),
    ):
        if r["family"] not in out:
            families.setdefault(r["family"], []).append(r)
    waiting = _followers(conn, run_id) if families else {}
    judged_of = {family: [p for p in members if not p["elsewhere"] and p["state"] != "cancelled"] or members
                 for family, members in families.items()}
    still = {family for family, members in families.items()
             if any(p["state"] in ("queued", "interrupted", *runs.ACTIVE) for p in members)}
    extreme = _extreme(conn, run_id, [p for family, judged in judged_of.items() if family not in still
                                      for p in judged if not _held(p)]) if automatic(conn, run_id) else {}
    found = {}
    for family, members in families.items():
        judged = judged_of[family]
        reasons = [{"task_id": p["id"], "product": p["product"], "why": why} for p in judged
                   if (why := _held(p) or extreme.get(p["id"]))]
        if family in still:
            standing, reasons = "open", []
        else:
            standing = "held" if reasons else "ready"
        found[family] = {
            "standing": standing, "reasons": reasons, "followers": waiting.get(family, 0),
            "asks": any(p["state"] == "waiting_for_decision" for p in members),
            "revised": any(pilot_revision.of_plan(p["plan"]) for p in members),
            "pilots": [{"task_id": p["id"], "product": p["product"], "self_score": p["self_score"]} for p in judged],
        }
    return found


def waiting_for_release(conn: sqlite3.Connection, run_id: str) -> bool:
    """Whether a person's release is all that is left for the run to go on: its pilots are built, nothing else of
    the wave is left to do, and followers wait for their family — none of which the run will release itself."""
    row = conn.execute("SELECT phase FROM run WHERE id = ?", (run_id,)).fetchone()
    if row is None or row["phase"] != "pilots" or pilots.wave_open(conn, run_id) or not _followers(conn, run_id):
        return False
    marks = ",".join("?" * (len(runs.ACTIVE) + 2))
    if conn.execute(f"SELECT 1 FROM task t WHERE t.run_id = ? AND t.state IN ({marks}) AND {pilots.IN_WAVE} LIMIT 1",
                    (run_id, *runs.ACTIVE, "queued", "interrupted")).fetchone():
        return False
    return not (automatic(conn, run_id) and any(
        f["standing"] == "ready" and f["followers"] for f in undecided(conn, run_id).values()))


def _let_go(conn: sqlite3.Connection, run: sqlite3.Row, family: str, by: str) -> None:
    conn.execute("INSERT OR IGNORE INTO pilot_release (portfolio_id, family_key, run_id, released_at, released_by) "
                 "VALUES (?, ?, ?, ?, ?)", (run["portfolio_id"], family, run["id"], now_iso(), by))
    conn.execute(
        "UPDATE task SET plan = json_set(COALESCE(plan, '{}'), '$.wave', json('true')) WHERE run_id = ? AND role = "
        f"'follower' AND COALESCE(family_key, '') = ? AND state NOT IN ({','.join('?' * len(runs.FINAL))})",
        (run["id"], family, *runs.FINAL))


def _end_wave(conn: sqlite3.Connection, run_id: str) -> bool:
    """Turn the run to its series once no family of the wave can still come to a decision that matters."""
    if any(f["standing"] == "open" or f["asks"] or f["followers"] for f in undecided(conn, run_id).values()) \
            or pilots.wave_open(conn, run_id):
        return False
    conn.execute("UPDATE run SET phase = 'series', updated_at = ? WHERE id = ?", (now_iso(), run_id))
    return True


def settle(conn: sqlite3.Connection, run_id: str) -> bool:
    """Release the families of an automatic run that are ready, one event each; answers whether the run is still in
    its pilot wave. Called within the transaction that takes the run's next product."""
    if not automatic(conn, run_id):
        return True
    run = conn.execute("SELECT id, portfolio_id FROM run WHERE id = ?", (run_id,)).fetchone()
    for family, f in undecided(conn, run_id).items():
        if f["standing"] == "ready":
            _let_go(conn, run, family, AUTO)
            runs.event(conn, run_id, None, "auto_released",
                       {"family": family, "followers": f["followers"], "pilots": f["pilots"]})
    return not _end_wave(conn, run_id)


def _known(conn: sqlite3.Connection, run_id: str, decisions: list[dict] | None) -> dict[str, dict]:
    """The decision per family, checked against the families that still wait for one."""
    families = undecided(conn, run_id)
    if decisions is None:
        said = {key: {} for key in families}
    else:
        said = {(d.get("family") or ""): d for d in decisions}
        if not said:
            raise PrismError("Name the families to release or to leave out.", code="release_empty", status_code=400)
        if gone := sorted(set(said) - set(families)):
            raise PrismError(
                f"No decision is open for {', '.join(f'“{g or NO_FAMILY}”' for g in gone[:5])}: it was "
                "released or left out meanwhile. Nothing was changed.", code="release_decided", status_code=409)
    if still := sorted(key for key in said if families[key]["standing"] == "open"):
        raise PrismError(
            f"Pilots of {', '.join(f'“{s or NO_FAMILY}”' for s in still[:5])} are still being worked on: "
            "release the family once they are done.", code="run_pilots_open", status_code=409)
    return said


def release(run_id: str, decisions: list[dict] | None = None, by: str = "you") -> dict:
    """A person releases families, leaves them out, or sends pilots of theirs back for revision (pilot_revision.py):
    such a family waits again once they are revised.

    ``decisions``: ``{family, release, playbook?}`` or ``{family, revise: [{task_id, note}]}`` for each family decided
    now; a family not named stays as it is.
    None decides every family that waits, releasing it. A run that had nothing left to do but wait for this goes on;
    one that works, or is paused for another reason, stays as it is, with the followers ready for it.
    """
    with store.writing() as conn:
        run = conn.execute("SELECT * FROM run WHERE id = ?", (run_id,)).fetchone()
        if run is None:
            raise PrismError("No run with this id in this workspace.", code="orchestration_not_found", status_code=404)
        if run["phase"] != "pilots":
            raise PrismError("This run has no pilots waiting for a release.", code="run_state", status_code=409)
        if run["state"] not in ("interrupted", "running"):
            raise PrismError(f"The run is {run['state']}; its families can no longer be released.", code="run_state",
                             status_code=409)
        said = _known(conn, run_id, decisions)
        back = {k: d["revise"] for k, d in said.items() if d.get("revise") is not None}
        if both := sorted(k for k in back if said[k].get("release") is not None):
            raise PrismError(f"“{both[0] or NO_FAMILY}” is either released, left out or revised, not two of them.",
                             code="release_invalid", status_code=400)
        goes_on = run["state"] == "interrupted" and waiting_for_release(conn, run_id)
        now = now_iso()
        released = sorted(k for k, d in said.items() if k not in back and d.get("release") is not False)
        out = sorted(set(said) - set(released) - set(back))
        # A run that waits for more than this keeps its pause: the revision waits for Resume with the rest.
        to = "queued" if goes_on or run["state"] == "running" else "interrupted"
        sent = [p for key in sorted(back) for p in pilot_revision.send_back(conn, run_id, key, back[key], to)]
        for key in released:
            _let_go(conn, run, key, by)
            conn.execute("UPDATE knowledge SET seen_at = ? WHERE run_id = ? AND author_role = 'pilot' AND seen_at IS "
                         f"NULL AND {knowledge.AUTHOR_FAMILY} = ?", (now, run_id, key))
            if key and str(said[key].get("playbook") or "").strip():
                _playbook(conn, run["portfolio_id"], key, str(said[key]["playbook"]).strip(), run_id, by)
        for key in out:
            conn.execute(
                "UPDATE task SET state = 'cancelled', note = ?, updated_at = ? WHERE run_id = ? AND role = "
                "'follower' AND COALESCE(family_key, '') = ? AND state IN ('queued','interrupted')",
                (NOT_RELEASED, now, run_id, key))
        if out:
            conn.execute("UPDATE run SET settings = json_set(COALESCE(settings, '{}'), '$.left_out', json(?)) "
                         "WHERE id = ?", (json.dumps(sorted(left_out(conn, run_id) | set(out))), run_id))
        _end_wave(conn, run_id)
        runs.event(conn, run_id, None, "released", {"released": released, "left_out": out, "revised": sorted(back)})
        if goes_on:
            conn.execute("UPDATE run SET state = 'running', pause_rule = NULL, note = NULL WHERE id = ?", (run_id,))
            conn.execute("UPDATE task SET state = 'queued', updated_at = ? WHERE run_id = ? AND state = 'interrupted'",
                         (now, run_id))
            runs.event(conn, run_id, None, "running", None)
        conn.execute("UPDATE run SET updated_at = ? WHERE id = ?", (now, run_id))
    return {**runs.get_run(run_id), "released": released, "left_out": out, "sent_back": [p["task_id"] for p in sent]}


def figures(conn: sqlite3.Connection, run_id: str, phase: str | None) -> dict:
    """The wave in figures, for the board's head: pilots, how many are built, their families, how many of those are
    released (``auto``: by the run itself), and how many families wait for a person while the run goes on with others
    and followers of them wait: those a run that releases itself holds, and in any other those whose pilot came back
    from a revision.
    The pilots without a family count as one family, as the release table shows them."""
    wave = conn.execute(
        "SELECT COUNT(*) AS total, COALESCE(SUM(state = 'finished'), 0) AS built, COUNT(DISTINCT COALESCE(family_key, "
        "'')) AS families, COALESCE(SUM(family_key IS NULL), 0) AS alone FROM task WHERE run_id = ? AND role = 'pilot'",
        (run_id,)).fetchone()
    rows = {r["family_key"]: r["released_by"] for r in conn.execute(
        "SELECT family_key, released_by FROM pilot_release WHERE run_id = ?", (run_id,))}
    # A release from before the products without a family had a row of their own.
    unrecorded = bool(wave["alone"]) and phase == "series" and rows and "" not in rows \
        and "" not in left_out(conn, run_id)
    by_itself = automatic(conn, run_id)
    held = sum(1 for f in undecided(conn, run_id).values() if f["followers"] and (
        f["standing"] == "held" if by_itself else f["revised"] and f["standing"] != "open")) if phase == "pilots" else 0
    return {"total": wave["total"], "built": wave["built"], "families": wave["families"] if wave["total"] else 0,
            "released": len(rows) + bool(unrecorded), "auto": sum(1 for by in rows.values() if by == AUTO),
            "held": held, "automatic": by_itself}


def _playbook(conn: sqlite3.Connection, portfolio_id: str, family: str, text: str, run_id: str, by: str) -> None:
    """The family's playbook as its knowledge entry: written the first time, a new version after that."""
    author = {"kind": "person", "role": "person", "label": by, "run_id": run_id}
    raw: dict[str, Any] = {"topic": knowledge.PLAYBOOK_TOPIC, "statement": text[:knowledge.MAX_TEXT], "estimated": False,
                           "basis": "Drawn from the family's pilots at their release, and read by a person.",
                           "scope": {"family": family}}
    sig = f"{knowledge.norm(knowledge.PLAYBOOK_TOPIC)}@{knowledge.scope_sig(knowledge.clean_scope(raw['scope'], family))}"
    row = conn.execute("SELECT id, version FROM knowledge WHERE portfolio_id = ? AND state = 'active' AND topic_sig = ?",
                       (portfolio_id, sig)).fetchone()
    if row is not None:
        knowledge.replace(conn, row["id"], row["version"], raw, "the pilots of a later run were released", author)
    else:
        knowledge.write(conn, portfolio_id, raw, author, default_family=family, distinct_from=[
            r[0] for r in conn.execute("SELECT id FROM knowledge WHERE portfolio_id = ? AND state = 'active'",
                                       (portfolio_id,))])
