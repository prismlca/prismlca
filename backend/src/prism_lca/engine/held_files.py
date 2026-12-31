"""Reading, replacing and removing one of our files while something else in the system has it open.

Windows refuses to replace or remove a file that anyone holds open without delete sharing — Python's own
``open`` does — and refuses to open one while it is being replaced. Most readers of a store take no lock, so a
read and a save of the same file can meet, and a virus scanner opens files whenever it likes. Either refusal is
a ``PermissionError`` and over within milliseconds. So each step here is tried again for about a second before
the refusal is passed on. It is passed on, never answered with "no such file" or "empty": the content is there,
and a caller that took it for empty would save over it. Linux refuses none of this; there, a refusal is a missing
permission and is reported a second later.

While Windows replaces a file, its name can also lead nowhere for a moment, and an open that falls into that moment
says there is no such file. A file that was never written says the same, and has to say it at once: most stores
start without one. What tells them apart is whether we were replacing that very file during the read, so each
replace is counted here. That is the whole picture, because one backend at a time works on a data directory
(``instance_lock.py``) and nobody else replaces our files.

A step that is tried again waits in the calling thread, with whatever locks it holds.
"""
from __future__ import annotations

import errno
import os
import threading
import time
from collections import Counter
from collections.abc import Callable
from pathlib import Path

#: The pauses between the tries. Short and many rather than few and long: readers that follow each other closely
#: leave only small gaps, and a try has to fall into one.
PAUSES_S = (0.005, 0.01, 0.02, *[0.04] * 24)

_counting = threading.Lock()
#: How often a replace of each path was begun and how often one was over, in this process.
_begun: Counter[str] = Counter()
_over: Counter[str] = Counter()


def patiently[T](step: Callable[[], T]) -> T:
    """Run ``step``, again after each pause while the system refuses it; the last refusal is raised."""
    for pause in PAUSES_S:
        try:
            return step()
        except PermissionError:
            time.sleep(pause)
    return step()


def _read[T](path: Path, step: Callable[[], T]) -> T:
    """Run ``step``, which reads ``path``. A failure while we were replacing the file says nothing about the file:
    it counts as a refusal, whatever Windows called it. With no replace beside it, the failure is the answer."""
    key = os.path.abspath(path)

    def once() -> T:
        over = _over[key]
        try:
            return step()
        except OSError as exc:
            if _begun[key] == over:  # none was under way when the read began, and none has begun since
                raise
            raise PermissionError(errno.EACCES, "The file was being replaced while it was read", str(path)) from exc

    return patiently(once)


def read_text(path: Path) -> str:
    return _read(path, lambda: path.read_text(encoding="utf-8"))


def read_bytes(path: Path) -> bytes:
    return _read(path, path.read_bytes)


def replace(source: Path, target: Path) -> None:
    """Put ``source`` in the place of ``target``. It counts as one replace with all its tries and the pauses between
    them: the name can still lead nowhere after a try that was refused."""
    key = os.path.abspath(target)
    with _counting:
        _begun[key] += 1
    try:
        patiently(lambda: os.replace(source, target))
    finally:
        with _counting:
            _over[key] += 1


def unlink(path: Path) -> None:
    """Remove the file; none there is fine."""
    patiently(lambda: path.unlink(missing_ok=True))
