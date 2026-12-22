"""Per-model AI chat history.

Each foreground model (database) has its own set of chats — mirrors the canvas: the chat lives
on the model's canvas. Stored in the active project's ``prism_meta`` dir, one file per chat with an index
keyed by database name (``engine/chat_files.py``). A message is ``{role, content, ts}`` plus — on assistant
turns that used tools — a ``tools`` list of traces, so a reloaded chat can still show HOW an answer came about.

Traces are capped here as well as in the caller (``TRACE_PREVIEW_CHARS`` in the agent): tool results
reach 30k characters each, and a 40-round run would otherwise add megabytes to a file that lives in
the user's project directory.

Two more fields sit on a chat, siblings, not nested:
``plan`` — the accepted revision of the list the assistant keeps — and ``run`` — whether a run is
going, and how the last one ended. Both are capped and cleaned here; the diagnostics for a bad plan
are the ``plan`` tool's job in main (``shared/plan.ts``), the store only refuses to grow. The tool
transcript of the last turn lives in its own file (``chat_transcripts``), not in this one.
"""
from __future__ import annotations

import threading
import uuid
import weakref
from pathlib import Path

from prism_lca.engine import chat_files, chat_transcripts
from prism_lca.engine._store import JsonFileStore, now_iso, prism_meta_dir

# Keep in step with TRACE_PREVIEW_CHARS / TRACE_ARGS_CHARS in frontend/src/main/ai/agent.ts.
# Enforced again here on purpose: the client is not the only defence against a chat file growing
# without bound.
#
# These drifted once and it cost a real diagnosis: the live trace was raised to 6,000 characters so
# that a batched call's result stays readable, while this kept storing 2,000 — so a run reviewed
# after the fact showed a third of what its own developer had watched happen, on tools returning
# 5,000+ characters. A stored trace exists precisely for the look back, so it may not be the
# shorter of the two.
_TRACE_PREVIEW_CHARS = 6_000
# Same value as the frontend's TRACE_ARGS_CHARS, for the reason above — the pair had drifted to 2,500
# live against 4,000 stored, and batching reaches both: an 18-parameter `edit_parameter` stored its
# arguments cut at exactly 4,000 while the live trace had shown 2,500 of them.
_TRACE_ARG_CHARS = 6_000
_MAX_TRACES = 200
#: The provider's web lookups on their trace row (main/ai/webLookups.ts): searches per row, pages per
#: search, cited pages per row, pages the reply opened. A reply searches a handful of times and each
#: search returns about ten pages; the caps only stop a runaway list.
_MAX_SEARCHES = 20
_MAX_PAGES = 20
_MAX_CITED = 30
_MAX_FETCHED = 20
_URL_CHARS = 1_000
_TITLE_CHARS = 300
_QUERY_CHARS = 500
_EXCERPT_CHARS = 300


def _text(value: object, limit: int) -> str:
    return value.strip()[:limit] if isinstance(value, str) else ""


def _cap_page(page: object, *, excerpt: bool = False) -> dict | None:
    """A web page as a trace keeps it: an http(s) address, its title, the cited passage. Else None."""
    if not isinstance(page, dict):
        return None
    url = _text(page.get("url"), _URL_CHARS)
    if not url.lower().startswith(("http://", "https://")):
        return None
    entry: dict = {"url": url}
    for key, limit in (("title", _TITLE_CHARS), ("excerpt", _EXCERPT_CHARS)):
        value = _text(page.get(key), limit)
        if value and (key == "title" or excerpt):
            entry[key] = value
    return entry


def _cap_searches(searches: object) -> list[dict]:
    """The searches of a web lookups row: search text, the pages that came back, the provider's error.
    ``results`` stays absent where the provider did not report them, and empty where none came back."""
    out: list[dict] = []
    for s in searches[:_MAX_SEARCHES] if isinstance(searches, list) else []:
        if not isinstance(s, dict):
            continue
        entry: dict = {}
        query = _text(s.get("query"), _QUERY_CHARS)
        if query:
            entry["query"] = query
        if isinstance(s.get("results"), list):
            entry["results"] = [p for p in (_cap_page(r) for r in s["results"][:_MAX_PAGES]) if p]
        error = _text(s.get("error"), 100)
        if error:
            entry["error"] = error
        if entry:
            out.append(entry)
    return out


def _cap_fetched(fetched: object) -> list[dict]:
    """The pages a reply opened through the provider: address, title, and the provider's error code
    where the page could not be opened."""
    out: list[dict] = []
    for f in fetched[:_MAX_FETCHED] if isinstance(fetched, list) else []:
        page = _cap_page(f)
        if not page:
            continue
        error = _text(f.get("error"), 100)
        if error:
            page["error"] = error
        out.append(page)
    return out


def _cap_traces(tools: object) -> list[dict]:
    """Keep a tool trace readable but bounded. Unknown keys are dropped, not trusted."""
    if not isinstance(tools, list):
        return []
    out: list[dict] = []
    for t in tools[:_MAX_TRACES]:
        if not isinstance(t, dict) or not t.get("name"):
            continue
        entry: dict = {"name": str(t["name"])}
        for key, limit in (("args", _TRACE_ARG_CHARS), ("preview", _TRACE_PREVIEW_CHARS), ("detail", _TRACE_PREVIEW_CHARS)):
            value = t.get(key)
            if isinstance(value, str) and value:
                entry[key] = value[:limit]
        if t.get("status") in {"ok", "rejected", "error"}:
            entry["status"] = t["status"]
        # itemsFailed: a batch call whose status is "ok" while some of its items were not applied.
        # It has to survive a reload for the same reason the trace does — that is when someone asks
        # what actually happened.
        for key in ("resultChars", "ms", "itemsFailed"):
            value = t.get(key)
            if isinstance(value, int):
                entry[key] = value
        # The provider's web lookups: what the answer's list of sources is read from after a reload.
        searches = _cap_searches(t.get("searches"))
        if searches:
            entry["searches"] = searches
        cited = t.get("cited")
        pages = [p for p in (_cap_page(c, excerpt=True) for c in cited[:_MAX_CITED]) if p] if isinstance(cited, list) else []
        if pages:
            entry["cited"] = pages
        fetched = _cap_fetched(t.get("fetched"))
        if fetched:
            entry["fetched"] = fetched
        out.append(entry)
    return out


#: Files per user message. The main process refuses more than ten before it gets this far; this is
#: the store refusing to grow without bound if that ever changes.
_MAX_ATTACHMENTS = 20


def _cap_attachments(attachments: object) -> list[dict]:
    """Keep the description of an attached file, never the file. Unknown keys are dropped.

    What survives is what the chat has to show after a reload and what a later turn needs to open the
    file again: the id (its handle in ``prism_meta/sources/``), the name, and the size. The content
    stays on disk, which is the whole point of storing attachments there.
    """
    if not isinstance(attachments, list):
        return []
    out: list[dict] = []
    for a in attachments[:_MAX_ATTACHMENTS]:
        if not isinstance(a, dict) or not a.get("id") or not a.get("name"):
            continue
        entry: dict = {"id": str(a["id"])[:200], "name": str(a["name"])[:400]}
        kind = a.get("kind")
        if kind in {"pdf", "image", "sheet", "text", "document"}:
            entry["kind"] = kind
        for key in ("bytes", "pages", "chars"):
            value = a.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                entry[key] = value
        sheets = a.get("sheets")
        if isinstance(sheets, list):
            named = [
                {"name": str(s.get("name"))[:200], "rows": int(s.get("rows") or 0), "columns": int(s.get("columns") or 0)}
                for s in sheets[:50]
                if isinstance(s, dict) and s.get("name")
            ]
            if named:
                entry["sheets"] = named
        out.append(entry)
    return out


# Keep in step with PLAN_LIMITS and the status/outcome unions in frontend/src/shared/plan.ts.
_PLAN_STEPS = 20
_PLAN_STEP_CHARS = 120
_PLAN_NOTE_CHARS = 300
_PLAN_TITLE_CHARS = 60
PLAN_STATUSES = ("pending", "in_progress", "blocked", "completed", "skipped")
RUN_STATES = ("idle", "running", "stopped", "interrupted")
RUN_OUTCOMES = (
    "answered", "rounds", "cost", "repetition", "stalled", "empty", "output_limit", "cancelled", "error",
    "interrupted",
)
_ID_CHARS = 60
#: The reason a failed turn failed, as main writes it ("HTTP 404 — …"); main cuts it to 600 itself.
_ERROR_CHARS = 600


def _is_int(value: object) -> bool:
    # `bool` is an `int` in Python and would store `True` as 1.
    return isinstance(value, int) and not isinstance(value, bool)


def cap_plan(plan: object) -> dict | None:
    """A plan as the store keeps it: capped, unknown keys dropped. Not a plan at all → None.

    Truncates rather than rejects — by the time a plan gets here main has validated it with a
    diagnostic for the model; this is the store refusing to grow if a caller ever does not. A step
    with an unknown status becomes ``pending`` rather than vanishing: an unfinished step must not be
    cut from the list quietly, that is the one rule the plan exists for.
    """
    if not isinstance(plan, dict):
        return None
    steps: list[dict] = []
    raw_steps = plan.get("steps")
    for st in (raw_steps if isinstance(raw_steps, list) else [])[:_PLAN_STEPS]:
        if not isinstance(st, dict) or not isinstance(st.get("step"), str) or not st["step"].strip():
            continue
        entry: dict = {
            "step": st["step"].strip()[:_PLAN_STEP_CHARS],
            "status": st["status"] if st.get("status") in PLAN_STATUSES else "pending",
        }
        note = st.get("note")
        if isinstance(note, str) and note.strip():
            entry["note"] = note.strip()[:_PLAN_NOTE_CHARS]
        steps.append(entry)
    title = plan.get("title")
    revision = plan.get("revision")
    updated = plan.get("updated")
    return {
        "title": title.strip()[:_PLAN_TITLE_CHARS] if isinstance(title, str) else "",
        "steps": steps,
        "revision": revision if _is_int(revision) and revision >= 0 else 0,
        "updated": updated[:40] if isinstance(updated, str) and updated else now_iso(),
    }


def cap_run(run: object) -> dict:
    """A run state as the store keeps it. Unknown keys dropped, an unknown state is ``idle``.

    A missing ``runId`` gets a fresh one rather than a refusal: the field is what lets main discard a
    late write from a superseded run, and an id nobody else holds is the safe reading of "none".
    """
    src = run if isinstance(run, dict) else {}
    run_id = src.get("runId")
    entry: dict = {
        "runId": run_id.strip()[:_ID_CHARS] if isinstance(run_id, str) and run_id.strip() else uuid.uuid4().hex[:12],
        "state": src["state"] if src.get("state") in RUN_STATES else "idle",
    }
    if src.get("outcome") in RUN_OUTCOMES:
        entry["outcome"] = src["outcome"]
    for key in ("startedAt", "endedAt"):
        value = src.get(key)
        if isinstance(value, str) and value:
            entry[key] = value[:40]
    for key in ("costUsd", "costLimitUsd"):
        value = src.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0:
            entry[key] = float(value)
    rounds = src.get("rounds")
    if _is_int(rounds) and rounds >= 0:
        entry["rounds"] = rounds
    turn_id = src.get("turnId")
    if isinstance(turn_id, str) and turn_id.strip():
        entry["turnId"] = turn_id.strip()[:_ID_CHARS]
    driver = _cap_driver(src.get("driver"))
    if driver:
        entry["driver"] = driver
    return entry


def _cap_driver(driver: object) -> dict | None:
    """Who drove a run when it was not the chat panel (a batch run): three short strings, or nothing."""
    if not isinstance(driver, dict):
        return None
    out = {key: driver[key].strip()[:120] for key in ("kind", "id", "label") if isinstance(driver.get(key), str)}
    return out if len(out) == 3 and all(out.values()) else None


def plan_progress(plan: object) -> dict | None:
    """What a chat list shows of a plan: its title and how far it got. ``skipped`` is not done."""
    if not isinstance(plan, dict):
        return None
    steps = [s for s in plan.get("steps") or [] if isinstance(s, dict)]
    return {
        "title": plan.get("title") or "",
        "completed": sum(1 for s in steps if s.get("status") == "completed"),
        "total": len(steps),
    }


PROVISIONAL_TITLE_CHARS = 60


def provisional_title(text: object, limit: int = PROVISIONAL_TITLE_CHARS) -> str:
    """The first words of a message as a stand-in chat title: whitespace collapsed, cut at a word
    boundary where one exists in the last third, an ellipsis marking the cut."""
    if not isinstance(text, str):
        return ""
    flat = " ".join(text.split())
    if len(flat) <= limit:
        return flat
    head = flat[:limit]
    space = head.rfind(" ")
    if space > limit * 2 // 3:
        head = head[:space]
    return head.rstrip(" ,;:.-") + "…"


def stored_message(m: dict, keep_ts: bool) -> dict:
    """One turn as a chat file keeps it: stamped now, or — ``keep_ts`` — with the time it carries."""
    # Content may be empty: a turn that only called tools, or was stopped before
    # it said anything, is still a turn — main stores one for every run so that its
    # trace, cost and stop reason survive, and its turn_id finds the transcript.
    content = m.get("content")
    ts = m.get("ts") if keep_ts and isinstance(m.get("ts"), str) and m["ts"] else now_iso()
    entry = {"role": m["role"], "content": content if isinstance(content, str) else "", "ts": ts}
    # The turn id is the key the transcript file is found under, and the
    # outcome why the turn stopped. Two places, one field: declared on ChatMessage
    # in api/v1/ai.py as well.
    turn_id = m.get("turn_id")
    if isinstance(turn_id, str) and turn_id.strip():
        entry["turn_id"] = turn_id.strip()[:_ID_CHARS]
    if m.get("outcome") in RUN_OUTCOMES:
        entry["outcome"] = m["outcome"]
    # Why a failed turn failed: the window shows it once, a reload loses it, and
    # afterwards nobody could say why the run ended. Declared on ChatMessage too.
    error = m.get("error")
    if isinstance(error, str) and error.strip():
        entry["error"] = error.strip()[:_ERROR_CHARS]
    traces = _cap_traces(m.get("tools"))
    if traces:
        entry["tools"] = traces
    attached = _cap_attachments(m.get("attachments"))
    if attached:
        entry["attachments"] = attached
    # What the turn cost, as OpenRouter billed it. Kept with the message rather than
    # only in the monthly total: the cost limit is a PER-RUN limit, so "what did that
    # answer cost" is the question the user actually has, and after a reload the
    # monthly figure in Settings cannot answer it.
    cost = m.get("cost")
    if isinstance(cost, (int, float)) and cost > 0:
        entry["cost"] = float(cost)
    # The research agents' share of it, for the same reason: after a reload the
    # summary line could otherwise only give the sum.
    research = m.get("research_cost")
    if isinstance(research, (int, float)) and not isinstance(research, bool) and research > 0:
        entry["research_cost"] = float(research)
    # Which endpoint served the turn. Kept for the same reason as the cost: it is
    # the answer to "why was this run four times slower than the last one", and
    # routing picks per request, so nothing else can reconstruct it afterwards.
    # The API accepted this field before this line existed and it was dropped
    # here in silence — the UI showed the name until the next reload.
    provider = m.get("provider")
    if isinstance(provider, str) and provider.strip():
        entry["provider"] = provider.strip()[:100]
    # What the turn consumed, so the chat header can add it up over the whole
    # conversation. The monthly ledger in Settings is per model and cannot tell
    # two chats apart, so nothing else can answer it after a reload. Written here
    # AND declared on the API model: the provider field above was accepted by the
    # API and dropped in silence right here, and the name showed until the next
    # reload. Two places, one field — miss either and the bug is invisible.
    for key in ("prompt_tokens", "cached_tokens", "completion_tokens", "context_tokens"):
        value = m.get(key)
        # `bool` is an `int` in Python and would store `True` as 1.
        if isinstance(value, int) and not isinstance(value, bool) and value > 0:
            entry[key] = value
    return entry


class SetAsideChats:
    """A model's chats with their tool transcripts, read before the model was deleted by a step that
    can still be taken back (``engine/model_aside.py``).

    The files their messages attach stay cited while this object is held — ``attachment_ids`` counts
    it — so a prune in between cannot take what a redo puts back. Only in the workspace it was read in.
    """

    __slots__ = ("chats", "transcripts", "where", "__weakref__")

    def __init__(self, chats: list[dict], transcripts: dict[str, bytes], where: Path) -> None:
        self.chats = chats
        self.transcripts = transcripts
        self.where = where


#: Every set-aside chat list an undo step still holds. Weak, so it goes with the step and nothing
#: needs cleaning up; the lock because a prune may read it while an undo adds to it.
_SET_ASIDE: weakref.WeakSet[SetAsideChats] = weakref.WeakSet()
_SET_ASIDE_LOCK = threading.Lock()


def repair_restored(directory: Path) -> None:
    """Rebuild the index lines of a chat store unpacked from a backup from its chat files, before it becomes a
    workspace's (chat_files.reconcile with ``every``). A backup copies a live folder file by file, so a chat
    written meanwhile can be archived older than its line, or its line without the file."""
    if chat_files.has_index(directory):
        index = chat_files.read_index(directory)
        if chat_files.reconcile(index, plan_progress, directory, every=True):
            chat_files.write_index(index, directory)


class ChatStore(JsonFileStore):
    # Not one JSON file any more (engine/chat_files.py); the base still supplies the class-wide lock. Every
    # mutation is a read-modify-write of a chat file and the index, and the renderer (user message) and the
    # Electron main (assistant message) may append concurrently.

    @staticmethod
    def _summary(entry: dict) -> dict:
        """What a chat list shows: the index line without the attachment ids it keeps for the pruner."""
        return {k: v for k, v in entry.items() if k != "attachments"}

    def _load(self) -> dict[str, list[dict]]:
        """The index: model name → index lines. The first read of a workspace that still has the single old
        file carries it over (chat_files.migrate); the first read in a process brings lines a crash left behind
        their chat files up to date (chat_files.reconcile). Both work on the directory resolved here, once."""
        directory = chat_files.chats_dir()
        if not chat_files.has_index(directory) and chat_files.legacy_path(directory).exists():
            with self._lock:
                if chat_files.chats_dir() != directory:  # switched before the lock: start over in this one
                    return self._load()
                if not chat_files.has_index(directory):
                    index = chat_files.migrate(plan_progress, directory)
                    chat_files.mark_reconciled(directory)
                    return index
        if chat_files.needs_reconcile(directory):
            with self._lock:
                if chat_files.chats_dir() != directory:  # as above: never write into the workspace that was left
                    return self._load()
                index = chat_files.read_index(directory)
                if chat_files.needs_reconcile(directory):
                    if chat_files.reconcile(index, plan_progress, directory):
                        chat_files.write_index(index, directory)
                    chat_files.mark_reconciled(directory)
                return index
        return chat_files.read_index(directory)

    def _save(self, index: dict[str, list[dict]]) -> None:
        chat_files.write_index(index)

    def _entry(self, chat: dict) -> dict:
        return chat_files.entry(chat, plan_progress)

    def _change(self, database: str, chat_id: str, change):
        """Read one chat, let ``change`` mutate it, write it and its index line back; return what ``change``
        returned. KeyError when the model has no such chat."""
        with self._lock:
            index = self._load()
            entries = index.get(database, [])
            at = next((i for i, e in enumerate(entries) if e["id"] == chat_id), None)
            chat = chat_files.read_chat(chat_id) if at is not None else None
            if chat is None:
                raise KeyError(chat_id)
            result = change(chat)
            chat_files.write_chat(chat)
            entries[at] = self._entry(chat)
            self._save(index)
            return result

    def _has(self, database: str, chat_id: str) -> bool:
        return any(e["id"] == chat_id for e in self._load().get(database, []))

    def list_chats(self, database: str) -> list[dict]:
        return [self._summary(e) for e in self._load().get(database, [])]

    def get_chat(self, database: str, chat_id: str) -> dict | None:
        return chat_files.read_chat(chat_id) if self._has(database, chat_id) else None

    def create_chat(self, database: str, title: str | None = None) -> dict:
        with self._lock:
            chat = {"id": uuid.uuid4().hex[:12], "title": title, "created": now_iso(),
                    "updated": now_iso(), "messages": []}
            chat_files.write_chat(chat)  # the file first: a kill before the index leaves only an unnamed file
            index = self._load()
            index.setdefault(database, []).insert(0, self._entry(chat))  # newest first
            self._save(index)
            return chat

    def append_messages(
        self, database: str, chat_id: str, messages: list[dict], *, keep_ts: bool = False
    ) -> dict:
        """Append turns, stamped now — or, with ``keep_ts`` (a bundle import restoring a conversation),
        with the time each one carries, so an imported chat does not read as if it happened today."""
        def change(c: dict) -> dict:
            for m in messages:
                entry = stored_message(m, keep_ts)
                c["messages"].append(entry)
                # Until the assistant names the chat (set_chat_title), the first words of the
                # first user message stand in — a list of "New chat" said nothing. A title once set is
                # never touched here.
                if not c.get("title") and entry["role"] == "user":
                    provisional = provisional_title(entry["content"])
                    if provisional:
                        c["title"] = provisional
            c["updated"] = (c["messages"][-1]["ts"] if keep_ts and c.get("messages") else None) or now_iso()
            return c

        return self._change(database, chat_id, change)

    def rename_chat(self, database: str, chat_id: str, title: str) -> None:
        def change(c: dict) -> None:
            c["title"] = title

        self._change(database, chat_id, change)

    def set_plan(self, database: str, chat_id: str, plan: object) -> dict | None:
        """Store the accepted plan revision (capped); None removes the field. Returns what was stored."""
        def change(c: dict) -> dict | None:
            capped = cap_plan(plan)
            if capped is None:
                c.pop("plan", None)
            else:
                c["plan"] = capped
            return capped

        return self._change(database, chat_id, change)

    def set_run(self, database: str, chat_id: str, run: object) -> dict:
        """Store the run state as main reports it. Last write wins — which run may write is main's call
        (it holds the runId of the current one and drops a superseded run's writes)."""
        def change(c: dict) -> dict:
            c["run"] = cap_run(run)
            return c["run"]

        return self._change(database, chat_id, change)

    def mark_interrupted(self) -> list[dict]:
        """At app start: every chat of every model still marked ``running`` was killed with the app.

        Nothing can be running before main has started, so whatever says so is a leftover — and it
        would otherwise lock the chat's input and Continue forever. The index line carries the run state, so
        only the chats it names as running are opened.
        """
        with self._lock:
            index = self._load()
            hit: list[dict] = []
            for database, entries in index.items():
                for at, e in enumerate(entries):
                    if not (isinstance(e.get("run"), dict) and e["run"].get("state") == "running"):
                        continue
                    chat = chat_files.read_chat(e["id"])
                    run = chat.get("run") if chat else None
                    if isinstance(run, dict) and run.get("state") == "running":
                        run["state"] = "interrupted"
                        run["outcome"] = "interrupted"
                        run["endedAt"] = now_iso()
                        chat_files.write_chat(chat)
                        hit.append({"database": database, "id": e["id"]})
                    if chat is not None:
                        entries[at] = self._entry(chat)
            if hit:
                self._save(index)
            return hit

    def save_transcript(self, database: str, chat_id: str, turn_id: str, history_after: list,
                        messages: list, inspected: list | None = None,
                        scored: list | None = None) -> int:
        """Write the chat's transcript file. Under the chat lock, so a delete cannot slip between the
        "does the chat exist" check and the write and leave an orphan file behind."""
        with self._lock:
            if not self._has(database, chat_id):
                raise KeyError(chat_id)
            return chat_transcripts.save(chat_id, turn_id, history_after, messages, inspected, scored)

    def delete_chat(self, database: str, chat_id: str) -> None:
        with self._lock:
            index = self._load()
            entries = index.get(database, [])
            index[database] = [e for e in entries if e["id"] != chat_id]
            self._save(index)  # the index first: a kill after it leaves only an unnamed file
            # Only if it was this model's chat — ids are unique, but a stale call with the wrong model
            # must not take another chat's file or transcript.
            if len(index[database]) != len(entries):
                chat_files.delete_chat(chat_id)
                chat_transcripts.delete(chat_id)

    def attachment_ids(self) -> set[str]:
        """Every attachment id any stored message of any model still names — what keeps a file alive.
        Chats set aside in this workspace count as stored: a redo puts them back. Stored chats are read off
        their index lines, which keep the ids their messages name."""
        here = prism_meta_dir()
        # Set-aside first, store second, both under the lock a set-aside is registered with: an undo
        # registers before it deletes and a redo writes back before it lets go, so a moving chat is
        # always seen in one of the two.
        with _SET_ASIDE_LOCK:
            aside = [a.chats for a in _SET_ASIDE if a.where == here]
            stored = list(self._load().values())
        ids: set[str] = {str(i) for entries in stored for e in entries for i in e.get("attachments") or []}
        for chats in aside:
            for chat in chats or []:
                for message in chat.get("messages", []):
                    for a in message.get("attachments") or []:
                        if isinstance(a, dict) and a.get("id"):
                            ids.add(str(a["id"]))
        return ids

    def rename_database(self, old: str, new: str) -> None:
        with self._lock:
            index = self._load()
            if old in index:
                # The chat files are keyed by chat id and stay where they are. Chats already under the new name
                # stayed behind in a rename that failed here (engine/model_cascade.py); this one takes it back.
                index[new] = index.pop(old) + index.get(new, [])
                self._save(index)

    def remove_database(self, database: str) -> None:
        with self._lock:
            index = self._load()
            if database in index:
                gone = index.pop(database) or []
                self._save(index)
                kept: list[dict] = []
                refusal: OSError | None = None
                for entry in gone:
                    try:
                        chat_files.delete_chat(entry["id"])
                        # A rename needs nothing (transcripts are keyed by chat id); a removal takes them along.
                        chat_transcripts.delete(entry["id"])
                    except OSError as exc:
                        kept.append(entry)
                        refusal = exc
                if refusal is not None:
                    # Named again, or nothing would ever find the files that are left.
                    index[database] = kept
                    self._save(index)
                    raise refusal

    def snapshot_database(self, database: str) -> SetAsideChats:
        """The model's chats and their transcripts as stored; their attachments stay cited meanwhile."""
        chats = [c for c in (chat_files.read_chat(e["id"]) for e in self._load().get(database) or []) if c]
        transcripts: dict[str, bytes] = {}
        for chat in chats:
            raw = chat_transcripts.read_raw(str(chat.get("id") or ""))
            if raw is not None:
                transcripts[chat["id"]] = raw
        aside = SetAsideChats(chats, transcripts, prism_meta_dir())
        with _SET_ASIDE_LOCK:
            _SET_ASIDE.add(aside)
        return aside

    def restore_database(self, database: str, aside: SetAsideChats) -> None:
        """Make the set-aside chats the model's chats again, each with its transcript."""
        back = {c.get("id") for c in aside.chats}
        with self._lock:
            for chat in aside.chats:
                chat_files.write_chat(chat)
            index = self._load()
            replaced = [e["id"] for e in index.pop(database, None) or []]
            if aside.chats:
                index[database] = [self._entry(c) for c in aside.chats]
            self._save(index)
            gone = [chat_id for chat_id in replaced if chat_id not in back]
            for chat_id in gone:
                chat_files.delete_chat(chat_id)
        chat_transcripts.delete_many(gone)
        for chat_id, raw in aside.transcripts.items():
            chat_transcripts.write_raw(chat_id, raw)
