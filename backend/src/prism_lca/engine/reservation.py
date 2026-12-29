"""The workspace reservation: while a run builds models unattended, nothing else changes the workspace.

A batch run writes into its models for minutes at a time and checks its own result afterwards; a person
editing the same workspace meanwhile would change what the run checks without the run knowing, and a
workspace switch would send the rest of its writes elsewhere. So the run reserves the workspace first.

- **One reservation at a time, in this process's memory.** A restart releases it — the run it belonged
  to is interrupted by the restart anyway and takes a new one when it resumes.
- **The run's own requests carry its token** in ``X-Prism-Reservation`` (read into
  :data:`CURRENT_RESERVATION` by the same middleware as the turn). They pass; everything else that
  would change the workspace is refused with 423 and a sentence that says what to do.
- **A token that is not the current one is refused, reservation or not.** A request of a run that has
  lost its reservation (stopped, taken over, restarted) must not write as if it were nobody's.
- **Taking it is an admission step.** :func:`acquire` holds the LCA lock and the project lock while it
  checks and takes, so a parameter write, a scenario window or a command already in flight finishes first,
  and an import still writing in the background refuses it (the same check a workspace switch makes).
  The run starts no background writers of its own: its calculations only fill caches.

What counts as a change is decided where the writes are: every check site calls
:func:`assert_may_write`. Reads stay free — a person may look at the models and read their reports
while the run works.

**A model can be handed over** (:func:`hand_over`): a person who takes over one worker's model may change
that model while the run goes on in the others. A write passes when the check site names the models it
writes and every one of them is handed over; a write that names none (workspace-wide: methods, the
library, a workspace switch, a model's name) still waits for the run.
"""
from __future__ import annotations

import secrets
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field

from prism_lca.errors import PrismError

#: The reservation token the current request carries, if any (``X-Prism-Reservation``).
CURRENT_RESERVATION: ContextVar[str | None] = ContextVar("prism_current_reservation", default=None)

#: What a token may look like on the wire; anything else is treated as a wrong token, not as none.
TOKEN_CHARS = 64


@dataclass
class _Held:
    token: str
    label: str
    since: float
    #: What the holder does, when it is no batch run (:func:`acquire`).
    doing: str | None = None
    #: Chats the run works in: deleting one would take away what the run resumes from.
    chats: set[str] = field(default_factory=set)
    #: Models the run has handed to the person (taken over): their writes pass while the run goes on.
    handed: set[str] = field(default_factory=set)


_lock = threading.Lock()
_held: _Held | None = None


def _reserved_error(label: str, what: str, doing: str | None = None) -> PrismError:
    if doing:
        return PrismError(f"{doing}, so {what} has to wait a moment.", code="workspace_reserved", situational=True,
                          status_code=423)
    return PrismError(
        f"The batch run “{label}” is building models in this workspace, so {what} has to wait until it "
        "ends. Stop the run, or take it over in its chat, to do it now.",
        code="workspace_reserved",
        situational=True,
        status_code=423,
    )


def _stale_error() -> PrismError:
    return PrismError(
        "This run no longer holds the workspace (it was stopped, taken over or restarted), so it may not "
        "change anything. Start or resume the run again.",
        code="reservation_lost",
        situational=True,
        status_code=409,
    )


def acquire(label: str, doing: str | None = None) -> dict:
    """Reserve the active workspace for a run. Returns ``{token, label, since}``. ``doing``: what holds it when that
    is no batch run but a short piece of work of the program itself, as the start of a sentence ("PrismLCA is
    saving a version of this portfolio"); a refused write then says that instead of naming a run to stop.

    Waits for the writes already in flight (lock order: LCA lock, then project lock — the order every
    other writer takes them in) and is refused while a background import writes or another run holds
    the reservation.
    """
    global _held
    from prism_lca.engine import ecoinvent, lca
    from prism_lca.engine.commands import PROJECT_LOCK

    label = " ".join(str(label or "").split())[:120] or "batch run"
    with lca._LCA_LOCK, PROJECT_LOCK:
        ecoinvent.assert_no_import_running("starting a batch run")
        with _lock:
            if _held is not None and _held.doing:
                raise _reserved_error(_held.label, "this", _held.doing)
            if _held is not None:
                raise PrismError(
                    f"The batch run “{_held.label}” already holds this workspace. Only one run can build "
                    "models at a time.",
                    code="workspace_reserved",
                    situational=True,
                    status_code=409,
                )
            _held = _Held(token=secrets.token_urlsafe(24), label=label, since=time.time(), doing=doing)
            return {"token": _held.token, "label": _held.label, "since": _held.since}


def release(token: str) -> bool:
    """Give the workspace back. Only the holder can; False when the token is not the current one."""
    global _held
    with _lock:
        if _held is None or not secrets.compare_digest(_held.token, str(token or "")):
            return False
        _held = None
        return True


def status() -> dict | None:
    """Who holds the workspace, as the window may show it — never the token."""
    with _lock:
        held = _held
    if held is None:
        return None
    return {"label": held.label, "since": held.since, "chats": sorted(held.chats), "handed": sorted(held.handed)}


def hand_over(token: str, database: str, chat_id: str | None = None) -> bool:
    """The run gives one model to the person: from now on a write that touches only handed-over models
    passes, and the model's chat is no longer the run's. Only the holder can; False otherwise."""
    with _lock:
        if _held is None or not secrets.compare_digest(_held.token, str(token or "")) or not database:
            return False
        _held.handed.add(str(database))
        if chat_id:
            _held.chats.discard(str(chat_id))
        return True


def own_chat(token: str, chat_id: str) -> bool:
    """Mark a chat as the run's, so nobody deletes it while the run works in it."""
    with _lock:
        if _held is None or not secrets.compare_digest(_held.token, str(token or "")):
            return False
        if chat_id:
            _held.chats.add(str(chat_id)[:120])
        return True


def _current_is_holder() -> bool | None:
    """True: the request carries the current token. False: it carries another. None: it carries none."""
    token = CURRENT_RESERVATION.get()
    if token is None:
        return None
    with _lock:
        held = _held
    return bool(held is not None and len(token) <= TOKEN_CHARS and secrets.compare_digest(held.token, token))


def assert_may_write(
    what: str = "changing this workspace",
    databases: Iterable[str] | Callable[[], Iterable[str] | None] | None = None,
) -> None:
    """Refuse a change the current request may not make: 423 while someone else holds the workspace,
    409 for a request whose run no longer holds it. ``what`` completes the sentence ("… so {what} has to
    wait until it ends"). Cheap; call it where the write is decided, under the lock that write takes.

    ``databases``: the models the write changes, where the check site knows them before it writes (or a
    function that says, asked only when it matters). A person's write that touches only models the run
    has handed over passes (:func:`hand_over`); without them the write counts as workspace-wide."""
    holder = _current_is_holder()
    if holder is True:
        return
    if holder is False:
        raise _stale_error()
    with _lock:
        held = _held
        handed = set(held.handed) if held is not None else set()
    if held is None:
        return
    if handed:
        named = databases() if callable(databases) else databases
        targets = {str(d) for d in named or () if d}
        if targets and targets <= handed:
            return
    raise _reserved_error(held.label, what, held.doing)


def assert_may_delete_chat(chat_id: str) -> None:
    """A chat the run works in is not deleted under it; every other chat is the person's."""
    with _lock:
        held = _held
        owned = held is not None and str(chat_id) in held.chats
    if owned and _current_is_holder() is not True:
        raise _reserved_error(held.label, "deleting its chat", held.doing)


def owner_tag() -> str | None:
    """A short tag of the run the current request belongs to, or None for anyone else's request.

    Calculations of the run run on their own cancellation channel with it: the Results page's Cancel and
    the same question asked by a person then never stop the run's calculation (api/v1/calc.py).
    """
    if _current_is_holder() is not True:
        return None
    token = CURRENT_RESERVATION.get() or ""
    return "run-" + token[:8]


@contextmanager
def checked_write(what: str) -> Iterator[None]:
    """A write checked where :func:`acquire` cannot slip in between the check and the write: under the LCA
    lock, the first one ``acquire`` takes (the orchestration data, which has no lock of its own; custom impact
    methods, which take the project lock inside it). A run that starts meanwhile waits for the write to
    finish, and a write that comes after it is refused."""
    from prism_lca.engine import lca

    with lca._LCA_LOCK:
        assert_may_write(what)
        yield


@contextmanager
def still() -> Iterator[None]:
    """Inside the block nothing can change the workspace: the LCA lock, then the project lock, the order every
    writer takes them in. For a check followed by a record that writes no model — accepting a model compares
    its fingerprint here — whoever holds the workspace. Store locks may be taken inside, never the other way
    round."""
    from prism_lca.engine import lca
    from prism_lca.engine.commands import PROJECT_LOCK

    with lca._LCA_LOCK, PROJECT_LOCK:
        yield


@contextmanager
def boundary() -> Iterator[None]:
    """The run's commit boundary: inside the block nothing can change the workspace (:func:`still`), and the
    request is the current holder's.

    A run publishes its result inside it: what it read there is what it records, with no change between
    the check and the write.
    """
    with still():
        if _current_is_holder() is not True:
            raise _stale_error()
        yield


def carried(fn):  # noqa: ANN001, ANN201 - wraps any callable
    """``fn`` with the current request's token, for a thread the request starts: a thread does not
    inherit the request's context, and the run's own background calculation must stay the run's."""
    token = CURRENT_RESERVATION.get()

    def run(*args, **kwargs):  # noqa: ANN002, ANN003, ANN202
        reset = CURRENT_RESERVATION.set(token)
        try:
            return fn(*args, **kwargs)
        finally:
            CURRENT_RESERVATION.reset(reset)

    return run


def _reset_for_tests() -> None:
    global _held
    with _lock:
        _held = None
