"""Reading a whole database out of the inventory file without keeping writers out of it.

The inventory file (``lci/databases.db``) is in SQLite's rollback-journal mode: as long as a read is under way,
no write can be committed, and a writer gives up after five seconds with "database is locked". One cursor over
all of ecoinvent's exchanges is such a read — about a second when the file is in memory, far longer when it has
to come from the disk, as after a start. So a reader that wants every row of a database takes them in slices
here: each slice is fetched whole, which ends the read and lets a waiting writer in before the next one.

Slices follow the table's own index, so nothing is sorted and each begins where the last one ended. Rows written
between two slices may or may not be seen; the readers here read background databases, which nobody edits.
"""
from __future__ import annotations

import sqlite3
from collections.abc import Iterator

#: Rows per slice. A bound on how long one read lasts, on a cold file too, and not on memory.
SLICE = 5_000


def activity_rows(con: sqlite3.Connection, database: str, columns: str) -> Iterator[tuple]:
    """``columns`` of every activity of ``database``, by code. ``columns`` is SQL of ours, never input."""
    return _slices(con, "activitydataset", "database", "code", database, columns)


def exchange_rows(con: sqlite3.Connection, database: str, columns: str) -> Iterator[tuple]:
    """``columns`` of every exchange of ``database``'s activities, by the activity's code.

    Every exchange, whatever its type: a slice is bounded by the rows it looks at, and a condition would let one
    slice run through the whole table for want of matches. A reader that needs ``data`` for some rows only asks
    for ``case when … then data end``.
    """
    return _slices(con, "exchangedataset", "output_database", "output_code", database, columns)


def _slices(con: sqlite3.Connection, table: str, owner: str, key: str, database: str,
            columns: str) -> Iterator[tuple]:
    last = ("", 0)
    while True:
        rows = con.execute(
            f"select {key}, id, {columns} from {table} where {owner} = ? and ({key}, id) > (?, ?) "
            f"order by {key}, id limit ?", (database, *last, SLICE)
        ).fetchall()
        for row in rows:
            yield row[2:]
        if len(rows) < SLICE:
            return
        last = rows[-1][:2]


def activities(database: str) -> Iterator:
    """Every activity of ``database`` as Brightway hands it out, read in slices through Brightway's connection."""
    from bw2data.backends import ActivityDataset as AD

    from prism_lca.engine.bootstrap import get_bd

    node = get_bd().Database(database).node_class
    last = ""
    while rows := list(AD.select().where((AD.database == database) & (AD.code > last)).order_by(AD.code).limit(SLICE)):
        for row in rows:
            yield node(row)
        last = rows[-1].code
