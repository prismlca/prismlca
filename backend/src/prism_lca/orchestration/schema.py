"""The orchestration database's tables, and the one way they come to exist.

Kept as Python rather than a ``.sql`` file beside it: the packaged backend carries Python modules on its
own, and a data file would need its own line in the bundle spec to arrive at all.

Migrations are additive only — a newer build adds tables and columns, never renames or drops one — and
``PRAGMA user_version`` says how far a file has come. A file from a *newer* build is refused rather than
written to: its tables may carry rules this build does not know.

IDs are UUIDs as text, times ISO-8601 UTC, JSON columns are marked ``-- JSON``. Later steps of the mode
(runs, tasks, knowledge, model bindings) add their tables as further versions.
"""
from __future__ import annotations

import sqlite3

from prism_lca.errors import PrismError

#: Each entry takes a file from the version before it to its own number (index + 1).
MIGRATIONS: list[str] = [
    # 1 — portfolios, sources, products and their revisions, the tree, profile and rule revisions.
    """
    CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

    CREATE TABLE portfolio (
      id TEXT PRIMARY KEY,
      name TEXT NOT NULL UNIQUE,
      overview_folder_id TEXT,
      created_at TEXT NOT NULL,
      archived_at TEXT
    );

    CREATE TABLE tree_node (
      id TEXT PRIMARY KEY,
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      parent_id TEXT REFERENCES tree_node(id),
      name TEXT NOT NULL,
      family_key TEXT,                      -- set when the node is a product family
      import_name TEXT,                     -- the category or family text an import placed it for; a
                                            --   renamed node keeps it, so the next import finds it again
      origin TEXT NOT NULL DEFAULT 'import' CHECK (origin IN ('import','user')),
      sort INTEGER NOT NULL DEFAULT 0,
      UNIQUE (portfolio_id, parent_id, name)
    );
    -- UNIQUE treats NULLs as distinct, so the top level needs its own rule.
    CREATE UNIQUE INDEX tree_node_root ON tree_node(portfolio_id, name) WHERE parent_id IS NULL;

    CREATE TABLE source (
      id TEXT PRIMARY KEY,
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      adapter TEXT NOT NULL,                -- 'file' (xlsx/csv)
      label TEXT NOT NULL,
      mapping TEXT NOT NULL,                -- JSON: column -> field, key fields, units. Never a secret.
      created_at TEXT NOT NULL
    );

    CREATE TABLE source_snapshot (
      id TEXT PRIMARY KEY,
      source_id TEXT NOT NULL REFERENCES source(id),
      taken_at TEXT NOT NULL,
      origin TEXT NOT NULL,                 -- JSON: file name, sha256, sheet
      stats TEXT NOT NULL                   -- JSON: new, changed, unchanged, missing, invalid, warnings
    );

    CREATE TABLE product (
      id TEXT PRIMARY KEY,                  -- our own UUID: never a row number, never a model name
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      source_id TEXT NOT NULL REFERENCES source(id),
      external_key TEXT NOT NULL,           -- article number or composite key, as the mapping builds it
      node_id TEXT REFERENCES tree_node(id),
      node_origin TEXT CHECK (node_origin IN ('import','classify','user')),
      family_key TEXT,
      classification TEXT NOT NULL DEFAULT 'pending'
        CHECK (classification IN ('pending','proposed','confirmed','unclassifiable')),
      classification_note TEXT,             -- the classifier's reason, or who confirmed
      near_duplicate_of TEXT REFERENCES product(id),
      current_revision_id TEXT,
      delivery TEXT NOT NULL DEFAULT 'present' CHECK (delivery IN ('present','missing')),
      UNIQUE (source_id, external_key)
    );
    CREATE INDEX product_portfolio ON product(portfolio_id, node_id);

    CREATE TABLE product_revision (         -- never changed once written
      id TEXT PRIMARY KEY,
      product_id TEXT NOT NULL REFERENCES product(id),
      snapshot_id TEXT NOT NULL REFERENCES source_snapshot(id),
      content_hash TEXT NOT NULL,           -- over `normalized`
      raw TEXT NOT NULL,                    -- JSON: cell values as read (stored values, never formulas)
      normalized TEXT NOT NULL,             -- JSON: the product's fields (normalize.py)
      provenance TEXT NOT NULL,             -- JSON per field: column, conversion, missing, problem
      created_at TEXT NOT NULL
    );
    CREATE INDEX product_revision_product ON product_revision(product_id, created_at);

    CREATE TABLE profile_revision (
      id TEXT PRIMARY KEY,
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      rev INTEGER NOT NULL,
      body TEXT NOT NULL,                   -- JSON (profile.py)
      created_at TEXT NOT NULL,
      created_by TEXT NOT NULL,
      UNIQUE (portfolio_id, rev)
    );

    CREATE TABLE rule_revision (            -- fixed rules: written by people only
      id TEXT PRIMARY KEY,
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      rev INTEGER NOT NULL,
      skills TEXT NOT NULL,                 -- JSON: [{id, name, sha256, body}], a frozen copy of the skills
      rules TEXT NOT NULL,                  -- JSON: [{id, text}], the portfolio's own extra lines
      created_at TEXT NOT NULL,
      created_by TEXT NOT NULL,
      UNIQUE (portfolio_id, rev)
    );
    """,
]

VERSION = len(MIGRATIONS)


def migrate(conn: sqlite3.Connection) -> None:
    """Bring a connection's file up to :data:`VERSION`, each step in its own transaction."""
    current = conn.execute("PRAGMA user_version").fetchone()[0]
    if current > VERSION:
        raise PrismError(
            "This workspace's orchestration data was written by a newer PrismLCA.",
            code="orchestration_newer",
            hint="Update PrismLCA to work with it; this version leaves the file untouched.",
            status_code=409,
        )
    for number in range(current, VERSION):
        try:
            conn.executescript(f"BEGIN; {MIGRATIONS[number]} PRAGMA user_version = {number + 1}; COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
