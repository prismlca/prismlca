"""An outdated model given back to review without a run: calculated again as it is, not built again.

**What may go back** (:func:`assess`). A model goes ``stale`` the moment something it was built against moves on
(bindings.py). Some of that a run has to answer — a changed system boundary, product data, fixed rules, a corrected
knowledge entry: the model itself has to change. Two things it does not: the indicators it is calculated with
(:data:`PROFILE_WITHOUT_RUN`), and a change someone made to the model outside a run — in the canvas, the chat or
through an MCP client, or upstream of it in the library or the project parameters. For those an AI run would only
calculate again what a person can see for themselves. What has moved on is read again from the records each time,
never from the stale reason, which names only the first thing that did.

**The run.** Going back is a run of kind ``recompute`` with one task per model (strategy ``recompute``): it
reserves the workspace like any run, can be paused and cancelled, and spends nothing. The main process takes each
task, checks the model with the gates that need no AI worker and measures its review signals
(main/orchestration/recomputeWork.ts), and ends it here (:func:`settle`), inside the run's commit boundary.

**Back in review** the model is what a run would have published: its fingerprint with the current indicators, its
results for every one of them, built against the current profile and rules, its gates' evidence and its signals as
measured now. Its binding carries ``after_build``: what changed since a run built it. A person accepts it; "accept
all green" leaves it out (review.py), so nobody takes it along without seeing that no run built it. The next run
that builds the model clears the mark.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from prism_lca import _log
from prism_lca.engine import model_fingerprint
from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import basis, knowledge, profile, review, store
from prism_lca.orchestration.portfolios import check_portfolio
from prism_lca.orchestration.runs import FINAL, event

#: What of the profile a model may have fallen behind on and still go back without a run, in basis.py's words:
#: the indicators it is calculated with. Everything else in the profile says how the model is built.
PROFILE_WITHOUT_RUN = frozenset({"indicators", "method family"})
#: A model changed since it was published — outside a run, or upstream of it — may go back without a run.
EDITS_WITHOUT_RUN = True
#: A change of the fixed rules needs a run: whether a model follows a rule only a worker checks.
RULES_WITHOUT_RUN = False

#: Models one request gives back at most.
MAX_AT_ONCE = 10_000
#: What a stale reason says after its first part when a model did not go back.
NOT_BACK = " Not back in review without a run: "
#: Changes ``after_build`` keeps, the newest last.
KEPT_CHANGES = 20


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _method_name(m: list | tuple) -> str:
    return " › ".join(str(p) for p in m)


def _revision_body(conn: sqlite3.Connection, rev_id: str | None) -> dict | None:
    row = conn.execute("SELECT body FROM profile_revision WHERE id = ?", (rev_id,)).fetchone() if rev_id else None
    return _load(row["body"]) if row else None


def _latest_body(conn: sqlite3.Connection, portfolio_id: str) -> dict | None:
    row = conn.execute("SELECT body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                       (portfolio_id,)).fetchone()
    return _load(row["body"]) if row else None


def _indicator_change(built: dict | None, now: dict | None) -> str:
    """``indicators added: Water use; removed: Land use`` — or what the profile page calls the change when the
    lists cannot be told apart (a family whose methods are not in this workspace)."""
    try:
        old = {tuple(m) for m in profile.indicators(built or {})}
        new = {tuple(m) for m in profile.indicators(now or {})}
    except Exception as exc:  # noqa: BLE001 - the methods of a family cannot be listed here: say less
        _log.swallowed(exc, "returning._indicator_change")
        return "indicators changed"
    added = [_method_name(m) for m in sorted(new - old)]
    removed = [_method_name(m) for m in sorted(old - new)]
    parts = ([f"added: {basis.named(added)}"] if added else []) + ([f"removed: {basis.named(removed)}"] if removed
                                                                   else [])
    return "indicators " + "; ".join(parts) if parts else "indicators changed"


def assess(conn: sqlite3.Connection, b: sqlite3.Row) -> dict:
    """What has moved on since the model was built, read from the records: ``needs_run`` — what only a run answers
    — and ``changes``, what may go back without one (said in ``after_build``). The model's own content is not read
    here (:func:`settle` compares its fingerprint). ``b`` is a binding row with its product's ``portfolio_id`` and
    ``current_revision_id``."""
    needs: list[str] = []
    changes: list[str] = []
    if b["current_revision_id"] != b["product_revision_id"]:
        needs.append("the product data changed (its work order “Product data updated” brings it up to date)")
    dep = _load(b["dependency"]) or {}
    if not dep or not b["fingerprint"]:
        needs.append("what it was built against is not on record")
        return {"needs_run": needs, "changes": changes}
    moved = basis.behind(conn, b["portfolio_id"], dep.get("profile_revision"), dep.get("rule_revision"))
    if "profile" in moved:
        other = [c for c in moved["profile"] if c not in PROFILE_WITHOUT_RUN] if moved["profile"] else ["profile"]
        now = _latest_body(conn, b["portfolio_id"])
        if other:
            needs.append(f"the profile changed: {basis.named(other)}")
        elif not profile.indicators(now or {}):
            # Calculated with none, it would pass every check and show no result at all.
            needs.append("the profile names no indicators to calculate")
        else:
            changes.append(_indicator_change(_revision_body(conn, dep.get("profile_revision")), now))
    if moved.get("fixed rules"):
        (changes if RULES_WITHOUT_RUN else needs).append(f"the fixed rules changed: {basis.named(moved['fixed rules'])}")
    stale = [u["id"] for u in knowledge.uses_of_binding(conn, b["id"]) if not u["current"]]
    if stale:
        needs.append(f"the knowledge {'entry' if len(stale) == 1 else 'entries'} it used changed: "
                     f"{basis.named(stale)}")
    return {"needs_run": needs, "changes": changes}


def without_run(moved: dict[str, list[str]]) -> bool:
    """Whether a model that is behind by ``moved`` (basis.behind) and nothing else may go back to review without a
    run: for the question a profile or rule change asks before it outdates models (bindings.outdate_behind)."""
    profile_ok = "profile" not in moved or all(c in PROFILE_WITHOUT_RUN for c in moved["profile"] or ["profile"])
    rules_ok = RULES_WITHOUT_RUN or "fixed rules" not in moved
    return bool(moved) and profile_ok and rules_ok


def names_indicators(conn: sqlite3.Connection, portfolio_id: str) -> bool:
    """Whether the portfolio's latest profile names an indicator to calculate a model with."""
    return bool(profile.indicators(_latest_body(conn, portfolio_id) or {}))


_BINDINGS = ("SELECT b.*, p.portfolio_id, p.current_revision_id FROM binding b JOIN product p ON p.id = b.product_id ")


def _outdated(conn: sqlite3.Connection, portfolio_id: str, ids: list[str] | None) -> list[sqlite3.Row]:
    where = "WHERE p.portfolio_id = ? AND b.state = 'stale'"
    if ids is None:
        return conn.execute(_BINDINGS + where + " ORDER BY p.external_key", (portfolio_id,)).fetchall()
    rows: list[sqlite3.Row] = []
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        rows += conn.execute(_BINDINGS + where + f" AND b.id IN ({','.join('?' * len(part))})",
                             (portfolio_id, *part)).fetchall()
    order = {bid: n for n, bid in enumerate(ids)}
    return sorted(rows, key=lambda r: order[r["id"]])


def _held(conn: sqlite3.Connection, product_id: str) -> bool:
    """Whether a run that has not ended still holds the product."""
    return conn.execute(
        "SELECT 1 FROM task k JOIN run r ON r.id = k.run_id WHERE k.product_id = ? AND r.state IN "
        f"('running','interrupted') AND k.state NOT IN ({','.join('?' * len(FINAL))})",
        (product_id, *FINAL)).fetchone() is not None


def _sorted(conn: sqlite3.Connection, rows: list[sqlite3.Row]) -> tuple[list[sqlite3.Row], list[dict]]:
    """The outdated models that may go back, and the others with the first thing that keeps each."""
    go: list[sqlite3.Row] = []
    stay: list[dict] = []
    for b in rows:
        why = assess(conn, b)["needs_run"]
        if not why and _held(conn, b["product_id"]):
            why = ["a run that has not ended holds it"]
        if why:
            stay.append({"binding_id": b["id"], "model": b["database"], "why": why})
        else:
            go.append(b)
    return go, stay


def _summary(go: list, stay: list[dict]) -> dict:
    reasons: dict[str, int] = {}
    for s in stay:
        reasons[s["why"][0]] = reasons.get(s["why"][0], 0) + 1
    return {"back": len(go), "stay": len(stay),
            "why": [{"reason": r, "models": n} for r, n in sorted(reasons.items(), key=lambda kv: -kv[1])]}


def preview(portfolio_id: str, ids: list[str] | None = None) -> dict:
    """How many of the portfolio's outdated models (or of ``ids``) would go back without a run, and why the others
    would not — what a person confirms before :func:`start`."""
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found",
                             status_code=404)
        check_portfolio(conn, portfolio_id)
        go, stay = _sorted(conn, _outdated(conn, portfolio_id, ids))
    return _summary(go, stay)


def start(portfolio_id: str, ids: list[str] | None = None) -> dict:
    """A run that gives the portfolio's outdated models (or ``ids``) back to review without a run, those that may
    go; the others stay outdated and are named with why. Refused when none may go."""
    if ids is not None and len(ids) > MAX_AT_ONCE:
        raise PrismError(f"At most {MAX_AT_ONCE:,} models go back at once.", code="invalid_value")
    with store.writing() as conn:
        portfolio = check_portfolio(conn, portfolio_id)
        prof = conn.execute("SELECT id FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                            (portfolio_id,)).fetchone()
        if prof is None:
            raise PrismError("This portfolio has no processing profile yet.", code="run_no_profile", status_code=409)
        rules = conn.execute("SELECT id FROM rule_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                             (portfolio_id,)).fetchone()
        go, stay = _sorted(conn, _outdated(conn, portfolio_id, ids))
        summary = _summary(go, stay)
        if not go:
            first = summary["why"][0]["reason"] if summary["why"] else "none of them is outdated"
            raise PrismError(f"No model goes back to review without a run: {first}.", code="recompute_none",
                             status_code=409, hint="A new run rebuilds these models.", details=summary)
        run_id, now = str(uuid.uuid4()), now_iso()
        title = f"Back to review: {len(go)} model{'' if len(go) == 1 else 's'} of {portfolio['name']}"
        conn.execute(
            "INSERT INTO run (id, portfolio_id, title, state, profile_revision_id, rule_revision_id, settings, kind, "
            "created_at, updated_at) VALUES (?, ?, ?, 'running', ?, ?, '{}', 'recompute', ?, ?)",
            (run_id, portfolio_id, title[:200], prof["id"], rules["id"] if rules else None, now, now))
        for sort, b in enumerate(go):
            conn.execute(
                "INSERT INTO task (id, run_id, product_id, product_revision_id, sort, state, binding_id, strategy, "
                "updated_at) VALUES (?, ?, ?, ?, ?, 'queued', ?, 'recompute', ?)",
                (str(uuid.uuid4()), run_id, b["product_id"], b["current_revision_id"], sort, b["id"], now))
        event(conn, run_id, None, "created", {"recompute": len(go), "left": len(stay)})
    return {"run_id": run_id, **summary, "left": stay[:200]}


# -- one model ------------------------------------------------------------------------------------------------
def _task(conn: sqlite3.Connection, task_id: str, lease: int) -> sqlite3.Row:
    task = conn.execute("SELECT t.*, r.portfolio_id, r.profile_revision_id, r.rule_revision_id FROM task t "
                        "JOIN run r ON r.id = t.run_id WHERE t.id = ?", (task_id,)).fetchone()
    if task is None or task["lease"] != lease or task["state"] in FINAL:
        raise PrismError("This task is no longer this worker's.", code="task_lost", status_code=409)
    if task["strategy"] != "recompute":
        raise PrismError("This task does not give a model back to review.", code="invalid_value", status_code=409)
    return task


def _binding(conn: sqlite3.Connection, task: sqlite3.Row) -> sqlite3.Row | None:
    return conn.execute(_BINDINGS + "WHERE b.id = ?", (task["binding_id"],)).fetchone()


def _stays(reason: str | None, why: str) -> str:
    """The stale reason of a model that did not go back: its first part, and why not."""
    base = (reason or "").split(NOT_BACK)[0].strip() or "Outdated."
    return (base + NOT_BACK + why.rstrip(".") + ".")[:1000]


def _finish(conn: sqlite3.Connection, task: sqlite3.Row, outcome: str, note: str | None,
            report: dict | None = None) -> None:
    conn.execute("UPDATE task SET state = 'finished', result = 'done', outcome = ?, note = ?, report = ?, "
                 "updated_at = ? WHERE id = ?",
                 (outcome, (note or "")[:2000] or None, _dump(report) if report else None, now_iso(), task["id"]))
    event(conn, task["run_id"], task["id"], "recomputed", {"outcome": outcome})


def _left(conn: sqlite3.Connection, b: sqlite3.Row | None) -> str | None:
    """Why the model no longer goes back, if it does not: it is not outdated any more, or something moved on that
    needs a run. Says it in the stale reason too."""
    if b is None or b["state"] != "stale":
        return "It is no longer outdated." if b is not None else "Its model is gone."
    why = assess(conn, b)["needs_run"]
    if not why:
        return None
    text = "; ".join(why)
    conn.execute("UPDATE binding SET stale_reason = ?, updated_at = ? WHERE id = ? AND state = 'stale'",
                 (_stays(b["stale_reason"], f"needs a new run: {text}"), now_iso(), b["id"]))
    return f"Needs a new run: {text}."


def begin(task_id: str, lease: int) -> dict:
    """Whether the task's model still goes back, and if it does, the model and the profile to check it against.
    A model that no longer goes back ends the task at once, as ``skipped``."""
    with store.writing() as conn:
        task = _task(conn, task_id, lease)
        b = _binding(conn, task)
        why = _left(conn, b)
        if why:
            _finish(conn, task, "skipped", why)
            return {"done": True, "outcome": "skipped", "note": why}
        body = _revision_body(conn, task["profile_revision_id"]) or {}
    body = {**body, "methods": profile.indicators(body)}
    return {"done": False, "model": b["database"], "profile": body}


def _edit_change(b: sqlite3.Row, old_methods: list | None) -> str | None:
    """What a model changed since it was published says in ``after_build``; None when it is as published."""
    try:
        fp = model_fingerprint.compute(b["database"], old_methods)
        if fp["fingerprint"] == b["fingerprint"] and fp["schema"] == b["fp_schema"]:
            return None
    except Exception as exc:  # noqa: BLE001 - an old method gone: the model cannot be compared, say so
        _log.swallowed(exc, "returning._edit_change")
        return "the model could not be compared with what was published"
    reason = b["stale_reason"] or ""
    if reason.startswith("Changed outside a run: "):
        # A part of the list ``after_build`` joins: the audit line's own full stop goes, the sentence ends elsewhere.
        line = reason.removeprefix("Changed outside a run: ").split(NOT_BACK)[0].strip()
        return "edited outside a run: " + line.removesuffix(".")
    return ("the model, or something it draws on (a process, a parameter, a custom method), "
            "changed since it was published")


def settle(task_id: str, lease: int, report: dict, signals: dict | None, methods: list | None) -> dict:
    """The end of one model, inside the run's commit boundary (the caller holds it): back in review with what was
    measured, or outdated still with why not."""
    with store.reading() as conn:
        task = _task(conn, task_id, lease)
        b = _binding(conn, task)
        dep = (_load(b["dependency"]) if b is not None else None) or {}
        built = _revision_body(conn, dep.get("profile_revision"))
    edit = None
    fingerprint: dict = {}
    if b is not None and report.get("passed"):
        old = (profile.indicators(built) or None) if built is not None else None
        edit = _edit_change(b, old)
        try:
            fingerprint = model_fingerprint.compute(b["database"], methods)
        except Exception as exc:  # noqa: BLE001 - a model that cannot be read does not go back, said so
            _log.swallowed(exc, "returning.settle fingerprint")
            report = {**report, "passed": False, "first": "The model or its indicators could not be read."}
    with store.writing() as conn:
        task = _task(conn, task_id, lease)
        b = _binding(conn, task)
        why = _left(conn, b)
        moved = basis.moved_on(conn, task["portfolio_id"], task["profile_revision_id"], task["rule_revision_id"])
        if not why and moved:
            why = f"Changed while it was calculated: {', '.join(moved)}."
        if not why and edit and not EDITS_WITHOUT_RUN:
            why = f"Needs a new run: {edit}."
        if why:
            _finish(conn, task, "skipped", why, report)
            return {"outcome": "skipped", "note": why}
        if not report.get("passed"):
            first = report.get("first") or "a check failed"
            conn.execute("UPDATE binding SET stale_reason = ?, updated_at = ? WHERE id = ? AND state = 'stale'",
                         (_stays(b["stale_reason"], first), now_iso(), b["id"]))
            _finish(conn, task, "failed", f"Stays outdated: {first}", report)
            return {"outcome": "failed", "note": first}
        found = assess(conn, b)["changes"] + ([edit] if edit else [])
        kept = (_load(b["after_build"]) or {}).get("changes") or []
        after = {"at": now_iso(), "run_id": task["run_id"], "task_id": task["id"],
                 "changes": [*[c for c in kept if c not in found], *found][-KEPT_CHANGES:]
                 or ["nothing it was built against changed; calculated again"]}
        uses = knowledge.uses_of_binding(conn, b["id"])
        dependency = {"fp_schema": fingerprint.get("schema"), "fingerprint": fingerprint.get("fingerprint"),
                      "product_revision": b["product_revision_id"], "profile_revision": task["profile_revision_id"],
                      "rule_revision": task["rule_revision_id"],
                      "knowledge": [{"id": u["id"], "version": u["version"]} for u in uses]}
        signals_kept = review.clean_signals(conn, signals, b["id"])
        conn.execute("UPDATE idx_model SET stale = 1 WHERE model = ? AND fingerprint != ?",
                     (b["database"], fingerprint.get("model")))
        conn.execute(
            "UPDATE binding SET state = 'needs_review', stale_reason = NULL, fingerprint = ?, fp_schema = ?, "
            "dependency = ?, gate_report = ?, signals = ?, after_build = ?, updated_at = ? WHERE id = ? "
            "AND state = 'stale'",
            (fingerprint.get("fingerprint"), fingerprint.get("schema"), _dump(dependency), _dump(report),
             _dump(signals_kept), _dump(after), now_iso(), b["id"]))
        review.store_results(conn, b["database"], signals_kept, fingerprint.get("fingerprint"), fingerprint.get("model"))
        _finish(conn, task, "returned", "Back in review: " + "; ".join(after["changes"]) + ".", report)
    return {"outcome": "returned", "after_build": after}
