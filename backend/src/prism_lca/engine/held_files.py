"""Reading, replacing and removing one of our files while something else in the system has it open.

Windows refuses to replace or remove a file that anyone holds open without delete sharing — Python's own
``open`` does — and refuses to open one while it is being replaced. Most readers of a store take no lock, so a
read and a save of the same file can meet, and a virus scanner opens files whenever it likes. Either refusal is
a ``PermissionError`` and over within milliseconds. So each step here is tried again for about a second before
the refusal is passed on. It is passed on, never answered with "no such file" or "empty": the content is there,
and a caller that took it for empty would save over it. Linux refuses none of this; there, a refusal is a missing
permission and is reported a second later.

A step that is tried again waits in the calling thread, with whatever locks it holds.
"""
from __future__ import annotations

import os
import time
from collections.abc import Callable
from pathlib import Path

#: The pauses between the tries. Short and many rather than few and long: readers that follow each other closely
#: leave only small gaps, and a try has to fall into one.
PAUSES_S = (0.005, 0.01, 0.02, *[0.04] * 24)


def patiently[T](step: Callable[[], T]) -> T:
    """Run ``step``, again after each pause while the system refuses it; the last refusal is raised."""
    for pause in PAUSES_S:
        try:
            return step()
        except PermissionError:
            time.sleep(pause)
    return step()


def read_text(path: Path) -> str:
    return patiently(lambda: path.read_text(encoding="utf-8"))


def read_bytes(path: Path) -> bytes:
    return patiently(path.read_bytes)


def replace(source: Path, target: Path) -> None:
    patiently(lambda: os.replace(source, target))


def unlink(path: Path) -> None:
    """Remove the file; none there is fine."""
    patiently(lambda: path.unlink(missing_ok=True))
