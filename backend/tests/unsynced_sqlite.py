"""SQLite without waiting for the disk, for the test run only.

SQLite asks the operating system to flush its files to the disk several times per commit, so that a power cut
cannot damage a database. A test makes about a hundred commits, because Brightway writes most rows on their
own, and everything it writes lies in a directory that goes when the run ends: there is nothing to protect.
On a Linux machine with ``/tmp`` in memory the flushes cost nothing; on Windows each one waits for the disk.

``synchronous = OFF`` leaves out the flushes and nothing else. Transactions, locks, journal modes and what
another connection or process sees stay as they are in the app, which keeps SQLite's own setting.
"""

from __future__ import annotations

import contextlib
import functools
import sqlite3


def install() -> None:
    """Every connection this process opens from now on leaves the flushes out. Has to run before the first
    import of a module that takes ``connect`` by name."""
    real = sqlite3.connect

    @functools.wraps(real)
    def connect(*args, **kwargs):
        connection = real(*args, **kwargs)
        # The statement reads the file's header, so a file that is no database, or is locked, refuses it.
        # The test that opened such a file is to meet that itself, in its own statement.
        with contextlib.suppress(sqlite3.Error):
            connection.execute("PRAGMA synchronous = OFF").close()
        return connection

    sqlite3.connect = connect
