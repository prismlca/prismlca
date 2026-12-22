"""The test run's SQLite connections do not wait for the disk (see :mod:`unsynced_sqlite`). Nothing else
would notice if they did again: every test would still pass, and the run on Windows would take hours."""

from __future__ import annotations

import contextlib
import sqlite3

import pytest


def test_brightways_databases_leave_the_flushes_out(client, project):
    from bw2data.backends import sqlite3_lci_db
    from bw2data.project import projects

    for database in (sqlite3_lci_db.db, projects.db):
        assert database.execute_sql("PRAGMA synchronous").fetchone() == (0,)


def test_a_file_that_is_no_database_is_refused_by_the_tests_own_statement(tmp_path):
    path = tmp_path / "notes.db"
    path.write_bytes(b"not a database, but long enough to have a header" * 4)
    with contextlib.closing(sqlite3.connect(path)) as con, pytest.raises(sqlite3.DatabaseError):
        con.execute("SELECT * FROM sqlite_master")
