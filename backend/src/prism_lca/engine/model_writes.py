"""How a write of many rows goes into a model without standing in the way of another writer, or losing to one.

A model's rows lie in two SQLite files, the inventory (``lci/databases.db``) and the parameters
(``parameters.db``), both in rollback-journal mode: one writer at a time, and each row saved on its own is a commit
of its own, several milliseconds in which nobody else can write. Two things follow.

A stream of single commits starves another writer. That one looks again every tenth of a second, finds the file
taken nearly every time and gives up after five seconds with "database is locked". A scenario comparison writes
every parameter of its model once per scenario, for half a minute.

And a writer that still has a read open is refused at once, without waiting: it would wait for a commit that waits
for its read to end, so SQLite does not let it. Saving rows while iterating over a query is such a write, and so is
a transaction that reads before it writes.

So a write of many rows is one transaction that asks for the right to write before it reads anything
(:func:`one_transaction`), and a writer that otherwise runs outside ``commands.PROJECT_LOCK`` takes the lock for the
length of that transaction (:func:`one_step`): there is then no second writer to meet.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager


@contextmanager
def one_transaction() -> Iterator[None]:
    """Many rows, one commit per file, in the parameter file and in the inventory. Nested, it becomes a savepoint.
    Taken back as a whole when the block raises.

    The inventory commits first, while the parameters can still be taken back: a reader that outlasts the wait can
    refuse that commit, and parameters kept without it would be marked evaluated over the old amounts. Whoever holds
    both files holds ``PROJECT_LOCK``, so nobody meets this one taking them the other way round."""
    from bw2data.backends import sqlite3_lci_db
    from bw2data.parameters import parameters

    with parameters.db.db.atomic("IMMEDIATE"), sqlite3_lci_db.db.atomic("IMMEDIATE"):
        yield


@contextmanager
def one_step() -> Iterator[None]:
    """:func:`one_transaction` under ``PROJECT_LOCK``, for a short write from outside the command bus: the values a
    scenario or sensitivity window sets, and the recalculation after them. Taken after ``lca._LCA_LOCK``. bw2data's
    registries, which such a write marks, are written under the lock with it (``engine/registry_writes.py``)."""
    from prism_lca.engine import registry_writes

    with registry_writes.held(), one_transaction():
        yield
