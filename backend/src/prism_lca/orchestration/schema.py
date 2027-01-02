"""The orchestration database's tables, and the one way they come to exist.

Kept as Python rather than a ``.sql`` file beside it: the packaged backend carries Python modules on its
own, and a data file would need its own line in the bundle spec to arrive at all.

Migrations are additive only — a newer build adds tables and columns, never renames or drops one — and
``PRAGMA user_version`` says how far a file has come. A file from a *newer* build is refused rather than
written to: its tables may carry rules this build does not know.

IDs are UUIDs as text, times ISO-8601 UTC, JSON columns are marked ``-- JSON``. Later steps of the mode
add their tables as further versions.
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
    # 2 — runs that build models: tasks and their attempts, the provisioning journal, the binding of a
    # product to its model, decision needs, assumptions, and the knowledge tables a later step fills.
    """
    CREATE TABLE run (
      id TEXT PRIMARY KEY,
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      title TEXT NOT NULL,
      state TEXT NOT NULL CHECK (state IN ('running','interrupted','done','cancelled')),
      profile_revision_id TEXT NOT NULL REFERENCES profile_revision(id),
      rule_revision_id TEXT REFERENCES rule_revision(id),
      settings TEXT NOT NULL,               -- JSON: provider, model, cost cap per product, …
      spent_usd REAL NOT NULL DEFAULT 0,
      note TEXT,                            -- why it stopped, when it did
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    CREATE INDEX run_portfolio ON run(portfolio_id, created_at);

    CREATE TABLE task (
      id TEXT PRIMARY KEY,
      run_id TEXT NOT NULL REFERENCES run(id),
      product_id TEXT NOT NULL REFERENCES product(id),
      product_revision_id TEXT NOT NULL REFERENCES product_revision(id),
      sort INTEGER NOT NULL,
      state TEXT NOT NULL CHECK (state IN ('queued','provisioning','running','gating','publishing',
        'waiting_for_decision','interrupted','needs_attention','taken_over','failed','cancelled','finished')),
      result TEXT CHECK (result IN ('done','deferred')),
      attempts INTEGER NOT NULL DEFAULT 0,
      lease INTEGER NOT NULL DEFAULT 0,     -- raised whenever a worker takes the task: older writes lose
      binding_id TEXT,
      chat_id TEXT,
      cost_usd REAL NOT NULL DEFAULT 0,     -- what its attempts spent, kept as they end
      note TEXT,                            -- why it stopped, for the person who looks at it
      updated_at TEXT NOT NULL,
      UNIQUE (run_id, product_id)
    );
    CREATE INDEX task_run ON task(run_id, sort);

    CREATE TABLE attempt (
      id TEXT PRIMARY KEY,
      task_id TEXT NOT NULL REFERENCES task(id),
      n INTEGER NOT NULL,
      turn_id TEXT NOT NULL UNIQUE,         -- the chat turn, chosen before it starts
      state TEXT NOT NULL CHECK (state IN ('running','ended','interrupted')),
      outcome TEXT,                         -- how the turn ended (the chat's run outcome)
      finish_status TEXT CHECK (finish_status IN ('done','deferred','waiting')),
      finish TEXT,                          -- JSON: summary, self_score, concerns (older: self_reason), open_points
      gate_report TEXT,                     -- JSON: the gates' answer to this attempt
      cost_usd REAL NOT NULL DEFAULT 0,
      started_at TEXT NOT NULL,
      ended_at TEXT,
      UNIQUE (task_id, n)
    );

    CREATE TABLE event (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      run_id TEXT NOT NULL,
      task_id TEXT,
      at TEXT NOT NULL,
      kind TEXT NOT NULL,
      detail TEXT                           -- JSON
    );
    CREATE INDEX event_run ON event(run_id, id);

    CREATE TABLE operation (                -- deterministic steps, written before they run
      id TEXT PRIMARY KEY,                  -- also the turn id the step runs under
      task_id TEXT NOT NULL REFERENCES task(id),
      kind TEXT NOT NULL,                   -- 'provision'
      target TEXT NOT NULL,                 -- JSON: the whole intended state
      state TEXT NOT NULL CHECK (state IN ('planned','done','conflict')),
      note TEXT,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );

    CREATE TABLE binding (                  -- a product and the model built for it
      id TEXT PRIMARY KEY,
      product_id TEXT NOT NULL REFERENCES product(id),
      database TEXT NOT NULL,               -- the model's name now; follows renames
      birth TEXT NOT NULL UNIQUE,           -- the id the model was created with (its provisioning operation)
      state TEXT NOT NULL CHECK (state IN ('incomplete','needs_review','accepted','stale','deleted')),
      product_revision_id TEXT NOT NULL,
      task_id TEXT,
      attempt_id TEXT,                      -- the attempt whose result was published
      fingerprint TEXT,
      fp_schema INTEGER,
      dependency TEXT,                      -- JSON: the dependency vector it was published against
      gate_report TEXT,                     -- JSON: the gates' evidence at publication
      updated_at TEXT NOT NULL
    );
    CREATE UNIQUE INDEX binding_live ON binding(product_id) WHERE state != 'deleted';

    CREATE TABLE decision_need (
      id TEXT PRIMARY KEY,
      task_id TEXT NOT NULL REFERENCES task(id),
      attempt_id TEXT NOT NULL REFERENCES attempt(id),
      question TEXT NOT NULL,
      body TEXT NOT NULL,                   -- JSON: affects, consequence, options, info_needed
      state TEXT NOT NULL CHECK (state IN ('open','answered','withdrawn')),
      answer TEXT,
      created_at TEXT NOT NULL,
      answered_at TEXT
    );

    CREATE TABLE assumption (
      id TEXT PRIMARY KEY,                  -- A-…, the marker written into the model
      key TEXT NOT NULL UNIQUE,             -- attempt + target + statement: the same call twice is one row
      task_id TEXT NOT NULL REFERENCES task(id),
      attempt_id TEXT NOT NULL REFERENCES attempt(id),
      target TEXT NOT NULL,                 -- JSON: kind, database, code / name, exchange
      statement TEXT NOT NULL,
      body TEXT NOT NULL,                   -- JSON: value, unit, basis, knowledge_id
      state TEXT NOT NULL CHECK (state IN ('pending','rendered')),
      created_at TEXT NOT NULL
    );

    CREATE TABLE knowledge (                -- the batch's shared decisions (written in a later step)
      id TEXT PRIMARY KEY,
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      family_key TEXT,
      version INTEGER NOT NULL,
      state TEXT NOT NULL CHECK (state IN ('active','withdrawn')),
      body TEXT NOT NULL,                   -- JSON: topic, statement, scope, value, unit, low, high, estimated, basis
      created_at TEXT NOT NULL,
      created_by TEXT NOT NULL
    );
    CREATE TABLE knowledge_version (
      knowledge_id TEXT NOT NULL REFERENCES knowledge(id),
      version INTEGER NOT NULL,
      body TEXT NOT NULL,
      reason TEXT,
      created_at TEXT NOT NULL,
      PRIMARY KEY (knowledge_id, version)
    );
    CREATE TABLE knowledge_use (            -- which version a model used, for invalidation later
      knowledge_id TEXT NOT NULL,
      version INTEGER NOT NULL,
      binding_id TEXT NOT NULL,
      attempt_id TEXT NOT NULL,
      how TEXT,
      PRIMARY KEY (knowledge_id, binding_id)
    );
    """,
    # 3 — what a run costs, one row per provider request as it is billed, and why a run waits.
    """
    ALTER TABLE run ADD COLUMN pause_rule TEXT;   -- user, budget, family_red, same_gate, provider, restart, off, error

    CREATE TABLE ledger (                   -- one row per provider request of a worker's attempt
      request_id TEXT PRIMARY KEY,          -- the transport's id of the request: a report seen twice is one row
      run_id TEXT NOT NULL REFERENCES run(id),
      task_id TEXT NOT NULL REFERENCES task(id),
      attempt_id TEXT NOT NULL REFERENCES attempt(id),
      leg TEXT NOT NULL,                    -- main, research, review, summary
      model TEXT NOT NULL,
      cost_usd REAL NOT NULL DEFAULT 0,     -- 0 when the provider named no cost
      prompt INTEGER NOT NULL DEFAULT 0,
      cached INTEGER NOT NULL DEFAULT 0,
      completion INTEGER NOT NULL DEFAULT 0,
      at TEXT NOT NULL
    );
    CREATE INDEX ledger_run ON ledger(run_id);
    CREATE INDEX ledger_attempt ON ledger(attempt_id);
    """,
    # 4 — consistency across products: knowledge entries with a typed key and a scope, each unique among the
    # active ones; who wrote an entry and whether a person has seen it; claims on a question; the pilot wave
    # and its release; how a follower starts (a copy of an earlier model, or new) and what it inherits.
    """
    ALTER TABLE knowledge ADD COLUMN key_sig TEXT;       -- typed key + scope, normalized: one active entry each
    ALTER TABLE knowledge ADD COLUMN topic_sig TEXT;     -- topic + scope, normalized: one active entry each
    ALTER TABLE knowledge ADD COLUMN author_role TEXT;   -- pilot, follower, person
    ALTER TABLE knowledge ADD COLUMN author_task_id TEXT;
    ALTER TABLE knowledge ADD COLUMN run_id TEXT;
    ALTER TABLE knowledge ADD COLUMN seen_at TEXT;       -- a person has seen it (a pilot release, or marked seen)
    ALTER TABLE knowledge ADD COLUMN updated_at TEXT;
    CREATE UNIQUE INDEX knowledge_key_live ON knowledge(portfolio_id, key_sig)
      WHERE state = 'active' AND key_sig IS NOT NULL;
    CREATE UNIQUE INDEX knowledge_topic_live ON knowledge(portfolio_id, topic_sig)
      WHERE state = 'active' AND topic_sig IS NOT NULL;

    ALTER TABLE knowledge_use ADD COLUMN task_id TEXT;
    ALTER TABLE knowledge_use ADD COLUMN inherited INTEGER NOT NULL DEFAULT 0;  -- came with a copied model
    ALTER TABLE knowledge_use ADD COLUMN at TEXT;
    CREATE INDEX knowledge_use_binding ON knowledge_use(binding_id);

    CREATE TABLE claim (                    -- one worker researches a question the family will need
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      key TEXT NOT NULL,                    -- topic + scope, normalized like knowledge.topic_sig
      topic TEXT NOT NULL,
      scope TEXT NOT NULL,                  -- JSON
      run_id TEXT NOT NULL,
      task_id TEXT NOT NULL,
      attempt_id TEXT NOT NULL,
      until TEXT NOT NULL,
      resolved_knowledge_id TEXT,
      created_at TEXT NOT NULL,
      PRIMARY KEY (portfolio_id, key)
    );

    ALTER TABLE run ADD COLUMN phase TEXT;               -- pilots, series; NULL: a run from before the pilot wave
    ALTER TABLE task ADD COLUMN role TEXT;               -- pilot, follower; NULL: built like a pilot
    ALTER TABLE task ADD COLUMN family_key TEXT;         -- the product's family when the run was created
    ALTER TABLE task ADD COLUMN plan TEXT;               -- JSON: why this role; how it starts, once provisioned

    CREATE TABLE pilot_release (            -- a person has seen a family's pilots and let its followers go
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      family_key TEXT NOT NULL,
      run_id TEXT NOT NULL REFERENCES run(id),
      released_at TEXT NOT NULL,
      released_by TEXT NOT NULL,
      PRIMARY KEY (portfolio_id, family_key, run_id)
    );

    ALTER TABLE binding ADD COLUMN stale_reason TEXT;    -- why it is stale, said where it is listed
    ALTER TABLE binding ADD COLUMN cloned_from TEXT;     -- JSON: the binding, model and product it was copied from

    ALTER TABLE assumption ADD COLUMN inherited_from TEXT;  -- the precedent's assumption it came with
    ALTER TABLE assumption ADD COLUMN marker TEXT;          -- the marker in the model when not its own id
    """,
    # 5 — review: the results a published model gave, what a person accepted (never changed afterwards), the
    # signals its review priority is scored from, canary references, and decision needs asked as one group.
    """
    CREATE TABLE idx_result (               -- a model's current results; keyed by the model, not the product
      model TEXT NOT NULL,                  -- the model's name now; follows renames (bindings.py)
      scenario TEXT NOT NULL DEFAULT '',
      demand TEXT NOT NULL,                 -- JSON: reference process code and amount
      method TEXT NOT NULL,                 -- JSON: the method tuple
      score REAL,
      unit TEXT,
      fingerprint TEXT NOT NULL,
      computed_at TEXT NOT NULL,
      PRIMARY KEY (model, scenario, demand, method)
    );

    CREATE TABLE accepted_result (          -- what a person accepted, as it was then; never changed
      id TEXT PRIMARY KEY,
      product_id TEXT NOT NULL REFERENCES product(id),
      binding_id TEXT NOT NULL,
      model TEXT NOT NULL,
      scenario TEXT NOT NULL DEFAULT '',
      demand TEXT NOT NULL,
      method TEXT NOT NULL,
      score REAL,
      unit TEXT,
      dependency TEXT NOT NULL,             -- JSON: the dependency vector it was accepted against
      accepted_at TEXT NOT NULL,
      accepted_by TEXT NOT NULL
    );
    CREATE INDEX accepted_result_product ON accepted_result(product_id, accepted_at);

    ALTER TABLE binding ADD COLUMN signals TEXT;         -- JSON: what the review priority is scored from
    ALTER TABLE binding ADD COLUMN accepted_at TEXT;
    ALTER TABLE binding ADD COLUMN accepted_by TEXT;

    ALTER TABLE product ADD COLUMN canary TEXT;          -- JSON: a known reference result; never in a briefing

    ALTER TABLE decision_need ADD COLUMN group_id TEXT;  -- the need of the group it was asked first as
    ALTER TABLE decision_need ADD COLUMN answered_by TEXT;
    ALTER TABLE decision_need ADD COLUMN became TEXT;    -- knowledge:K-…, or once

    -- JSON: the review thresholds. Not in the profile: changing how models are shown must not outdate them.
    ALTER TABLE portfolio ADD COLUMN review_settings TEXT;
    """,
    # 6 — the model index (keyed by the model alone, no product in it: model_index/), work orders that maintain
    # many models at once with their frozen targets, what a maintenance task came to, the journal's before and
    # after of each step, and the backup each target's model had before its first step.
    """
    CREATE TABLE idx_model (
      model TEXT PRIMARY KEY,               -- the model's name now; follows renames (bindings.py)
      fingerprint TEXT NOT NULL,            -- the model hash it was indexed at (engine/model_fingerprint.py)
      stale INTEGER NOT NULL DEFAULT 0,     -- 1: changed since; a filter treats it as not indexed
      reference_code TEXT,
      reference_unit TEXT,
      processes INTEGER NOT NULL DEFAULT 0,
      indexed_at TEXT NOT NULL
    );
    CREATE TABLE idx_process (
      model TEXT NOT NULL,
      code TEXT NOT NULL,
      name TEXT,
      location TEXT,
      unit TEXT,
      is_reference INTEGER NOT NULL DEFAULT 0,
      cpc TEXT,
      isic TEXT,
      PRIMARY KEY (model, code)
    );
    CREATE TABLE idx_input (
      model TEXT NOT NULL,
      process_code TEXT NOT NULL,
      uid TEXT,
      is_reference INTEGER NOT NULL,        -- an input of the reference process
      boundary INTEGER NOT NULL,            -- from outside the model (background, library, another model)
      input_db TEXT NOT NULL,
      input_code TEXT NOT NULL,
      input_name TEXT,
      input_product TEXT,
      input_location TEXT,
      cpc TEXT,
      material TEXT,                        -- material class from the CPC code (model_index/materials.py)
      amount REAL,
      formula TEXT,
      unit TEXT
    );
    CREATE INDEX idx_input_model ON idx_input(model, process_code);
    CREATE TABLE idx_tag (
      model TEXT NOT NULL,
      process_code TEXT NOT NULL,
      dimension TEXT NOT NULL,
      value TEXT NOT NULL
    );
    CREATE INDEX idx_tag_model ON idx_tag(model, process_code);
    ALTER TABLE idx_result ADD COLUMN model_hash TEXT;   -- the model hash the result was computed on
    ALTER TABLE idx_result ADD COLUMN method_hash TEXT;  -- the method's own hash then (factors and unit)

    CREATE TABLE work_order (
      id TEXT PRIMARY KEY,
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      title TEXT NOT NULL,
      origin TEXT NOT NULL CHECK (origin IN ('user','resync','knowledge')),
      state TEXT NOT NULL CHECK (state IN ('draft','started','cancelled')),
      selection TEXT NOT NULL DEFAULT '',   -- the filter as written
      intent TEXT NOT NULL DEFAULT '',      -- what should change, in words
      plan TEXT,                            -- JSON: the typed steps (work_plan.py)
      ambiguous TEXT NOT NULL DEFAULT 'decide' CHECK (ambiguous IN ('decide','agent')),
      dry_run TEXT,                         -- JSON: when, the counts, the selection and plan it was made for
      run_id TEXT,
      created_at TEXT NOT NULL,
      updated_at TEXT NOT NULL
    );
    CREATE INDEX work_order_portfolio ON work_order(portfolio_id, created_at);

    CREATE TABLE work_target (              -- one target as the last dry run found it; frozen when the order starts
      work_order_id TEXT NOT NULL REFERENCES work_order(id),
      product_id TEXT NOT NULL REFERENCES product(id),
      binding_id TEXT,
      model TEXT,
      fingerprint TEXT,                     -- the model hash the dry run read
      verdict TEXT NOT NULL CHECK (verdict IN ('would_change','unchanged','no_match','ambiguous','not_ready')),
      ops TEXT,                             -- JSON: the materialized operations, with absolute target values
      detail TEXT,                          -- JSON: what each step found, and why
      content TEXT,                         -- the model's content digest the dry run read; Start compares it
      question TEXT,                        -- JSON: why it is ambiguous, and the options to choose from
      choice TEXT,                          -- JSON: the answer (an option, the AI worker, or skip)
      run_id TEXT,                          -- the run that carried it out (a work order can have follow-ups)
      sort INTEGER NOT NULL,
      PRIMARY KEY (work_order_id, product_id)
    );

    ALTER TABLE run ADD COLUMN kind TEXT;            -- NULL: builds models; 'maintenance': a work order's run
    ALTER TABLE run ADD COLUMN work_order_id TEXT;
    ALTER TABLE task ADD COLUMN strategy TEXT;       -- NULL: builds; 'apply_plan' (deterministic) or 'agent'
    ALTER TABLE task ADD COLUMN outcome TEXT;        -- maintenance: changed, unchanged, skipped, needs_decision, failed
    ALTER TABLE task ADD COLUMN report TEXT;         -- JSON, maintenance: what each step did, lead result before/after

    ALTER TABLE operation ADD COLUMN step TEXT;      -- the step of the task it carries out (one task has several)
    ALTER TABLE operation ADD COLUMN before TEXT;    -- JSON: the state expected before the write
    ALTER TABLE operation ADD COLUMN after TEXT;     -- JSON: the absolute state after it, never a factor
    ALTER TABLE operation ADD COLUMN outcome TEXT;   -- applied, already, conflict, failed
    ALTER TABLE operation ADD COLUMN payload TEXT;   -- JSON: what the step does; a retry with another payload is refused

    CREATE TABLE backup (                   -- a model as it was before a work order changed it (backups.py)
      id TEXT PRIMARY KEY,
      kind TEXT NOT NULL CHECK (kind IN ('before_task','before_restore')),
      task_id TEXT NOT NULL REFERENCES task(id),
      binding_id TEXT NOT NULL,
      model TEXT NOT NULL,                  -- its name when saved; the binding follows renames
      birth TEXT NOT NULL,
      content TEXT NOT NULL,                -- the model's content digest when saved (engine/model_fingerprint.py)
      fingerprint TEXT,                     -- the model hash then, upstream included
      sha256 TEXT NOT NULL,                 -- of the restore point file, checked before every use
      binding TEXT NOT NULL,                -- JSON: the whole binding row before the work order
      results TEXT NOT NULL,                -- JSON: the model's idx_result rows then
      assumptions TEXT NOT NULL,            -- JSON: the binding's assumption rows then (id, state, body)
      knowledge TEXT NOT NULL,              -- JSON: the binding's knowledge_use rows then
      created_at TEXT NOT NULL,
      restored_at TEXT,
      restore_op TEXT                       -- the journal step of the restore that put it back
    );
    CREATE UNIQUE INDEX backup_task ON backup(task_id, kind);
    """,
    # 7 — portfolios of thousands of products: the lookups every board, queue and filter makes by product, task,
    # binding or model get their indexes; a backup whose file was freed under the storage limit keeps its row.
    """
    CREATE INDEX task_product ON task(product_id);
    CREATE INDEX task_binding ON task(binding_id);
    CREATE INDEX task_run_state ON task(run_id, state, sort);
    CREATE INDEX assumption_task ON assumption(task_id);
    CREATE INDEX operation_task ON operation(task_id);
    CREATE INDEX ledger_task ON ledger(task_id);
    CREATE INDEX decision_need_task ON decision_need(task_id, state);
    CREATE INDEX binding_database ON binding(database);
    CREATE INDEX accepted_result_binding ON accepted_result(binding_id, accepted_at);
    CREATE INDEX knowledge_use_knowledge ON knowledge_use(knowledge_id);
    CREATE INDEX product_family ON product(portfolio_id, family_key);
    CREATE INDEX event_kind ON event(run_id, kind);

    ALTER TABLE idx_model ADD COLUMN checked_at TEXT;  -- when its hash was last compared with the model's
    CREATE INDEX idx_model_checked ON idx_model(checked_at);

    ALTER TABLE backup ADD COLUMN bytes INTEGER;       -- the file's size when written
    ALTER TABLE backup ADD COLUMN freed_at TEXT;       -- the file was deleted under the storage limit (storage.py)
    -- Freeing files (storage.py) walks the kept backups oldest first and asks whether each is its model's newest.
    CREATE INDEX backup_kept ON backup(created_at) WHERE freed_at IS NULL;
    CREATE INDEX backup_birth ON backup(birth, created_at);
    """,
    # 8 — the model index compares tens of thousands of models without reading them: per model the stamp of
    # what its hash was read from (engine/fingerprint_witness.py) and the databases that read went into.
    """
    ALTER TABLE idx_model ADD COLUMN stamp TEXT;   -- NULL: compare by the hash once, which writes one
    ALTER TABLE idx_model ADD COLUMN reads TEXT;   -- JSON list of database names besides the model
    """,
    # 9 — an outdated model given back to review without a run (returning.py): what changed since a run built it.
    # A run of kind 'recompute' and its tasks of strategy 'recompute' carry that out.
    """
    ALTER TABLE binding ADD COLUMN after_build TEXT;  -- JSON: when, by which task, and what changed since its build
    """,
    # 10 — the index finds a model's reference process by the rule the model view and the model hash use
    # (engine/reference_rank.py). Its own copy of the rule before counted exchanges whose process is gone and read
    # an exchange's type from the column, not from its data, so a stored reference could name another process.
    # The model hash did not move, and rows are only read again when it does: an empty hash makes the next refresh
    # index every model once more. Until then each counts as not indexed; its results stay (keyed by the hash).
    """
    UPDATE idx_model SET fingerprint = '', stamp = NULL, stale = 1;
    """,
    # 11 — reference values a model is checked against (references.py): a value the customer delivered for a
    # product, a range researched in the literature for a family, and accepted models a person made their family's
    # anchor. None of them reaches a briefing, a profile or a product's hash, so none can make a model outdated. A
    # product's canary becomes its supplier value; the canary column stays, unread. Run again, it changes nothing.
    """
    CREATE TABLE IF NOT EXISTS supplier_value (           -- never in a briefing
      product_id TEXT PRIMARY KEY REFERENCES product(id),
      value REAL NOT NULL,
      unit TEXT NOT NULL,
      per TEXT NOT NULL,                    -- 'piece' (as sold), 'kg', 'l' or a counted unit as written
      method TEXT NOT NULL,                 -- JSON: the method key it is for
      tolerance REAL NOT NULL,              -- a factor: within value / t … value × t
      source TEXT NOT NULL DEFAULT '',
      boundary TEXT NOT NULL DEFAULT '',
      origin TEXT NOT NULL CHECK (origin IN ('import','person')),
      origin_ref TEXT,                      -- the snapshot an imported value came with
      set_at TEXT NOT NULL,
      set_by TEXT NOT NULL
    );

    CREATE TABLE IF NOT EXISTS literature_range (         -- one research of a family; never in the knowledge base
      id TEXT PRIMARY KEY,
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      family_key TEXT NOT NULL,
      version INTEGER NOT NULL,
      state TEXT NOT NULL CHECK (state IN ('current','replaced')),
      fit TEXT NOT NULL,                    -- JSON: method, boundary, stages, country it was researched for
      asked TEXT NOT NULL,                  -- JSON: exactly what the search was told
      outcome TEXT NOT NULL CHECK (outcome IN ('running','found','none','failed')),
      studies TEXT NOT NULL DEFAULT '[]',   -- JSON: each study as given, with the program's verdict
      ranges TEXT NOT NULL DEFAULT '[]',    -- JSON: per basis {basis, low, high, n, unit}
      paragraph TEXT NOT NULL DEFAULT '',
      queries TEXT NOT NULL DEFAULT '[]',   -- JSON: the searches the provider reported
      note TEXT,
      model TEXT,
      cost_usd REAL NOT NULL DEFAULT 0,
      run_id TEXT,                          -- NULL: started by a person, outside a run
      created_at TEXT NOT NULL,
      created_by TEXT NOT NULL,
      UNIQUE (portfolio_id, family_key, version)
    );
    CREATE INDEX IF NOT EXISTS literature_range_family ON literature_range(portfolio_id, family_key, state);

    CREATE TABLE IF NOT EXISTS reference_ledger (         -- one provider request of a research, booked as it is reported
      request_id TEXT PRIMARY KEY,
      research_id TEXT NOT NULL REFERENCES literature_range(id),
      run_id TEXT,
      model TEXT NOT NULL,
      cost_usd REAL NOT NULL DEFAULT 0,
      prompt INTEGER NOT NULL DEFAULT 0,
      cached INTEGER NOT NULL DEFAULT 0,
      completion INTEGER NOT NULL DEFAULT 0,
      at TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS reference_ledger_run ON reference_ledger(run_id);

    CREATE TABLE IF NOT EXISTS anchor (                   -- an accepted model a person made its family's reference
      binding_id TEXT PRIMARY KEY,
      product_id TEXT NOT NULL REFERENCES product(id),
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      family_key TEXT NOT NULL,             -- its product in another family now: it rests
      accepted_at TEXT NOT NULL,            -- the acceptance it stands on; accepted again since: it rests
      tolerance REAL,                       -- a factor; NULL: the portfolio's default
      set_at TEXT NOT NULL,
      set_by TEXT NOT NULL
    );
    CREATE INDEX IF NOT EXISTS anchor_family ON anchor(portfolio_id, family_key);

    INSERT OR IGNORE INTO supplier_value (product_id, value, unit, per, method, tolerance, source, boundary, origin, set_at, set_by)
      SELECT id, json_extract(canary, '$.value'), COALESCE(json_extract(canary, '$.unit'), ''), 'piece',
             json_extract(canary, '$.method'), 1 + COALESCE(json_extract(canary, '$.tolerance'), 0.5),
             COALESCE(json_extract(canary, '$.source'), ''), '', 'person',
             COALESCE(json_extract(canary, '$.set_at'), ''), COALESCE(json_extract(canary, '$.set_by'), 'you')
      FROM product WHERE canary IS NOT NULL AND json_valid(canary)
        AND json_type(canary, '$.value') IN ('integer','real') AND json_extract(canary, '$.value') != 0
        AND json_type(canary, '$.method') = 'array';
    """,
    # The product data a family was set on, so that a later delivery with another name or category shows
    # (family_behind.py). When the families of an older file were set is not on record: they count from its data now.
    """
    ALTER TABLE product ADD COLUMN family_revision_id TEXT;
    UPDATE product SET family_revision_id = current_revision_id WHERE family_key IS NOT NULL;
    """,
    # 13 — what each model has seen of the knowledge base (knowledge_seen.py), and the entries a re-check target
    # holds. Models published before get their rows once, from the start of the attempt that published them.
    """
    CREATE TABLE knowledge_seen (            -- an entry, at a version, shown to or judged by a model's worker
      binding_id TEXT NOT NULL,
      knowledge_id TEXT NOT NULL,
      version INTEGER NOT NULL,
      how TEXT NOT NULL CHECK (how IN ('shown','applied','satisfied','not_applicable')),
      reason TEXT,                          -- a re-check worker's one sentence
      task_id TEXT,                         -- the task that recorded it
      attempt_id TEXT,
      product_revision_id TEXT NOT NULL,    -- the product data it was seen under; new data opens it again
      family_key TEXT,                      -- the family it was seen under
      at TEXT NOT NULL,
      PRIMARY KEY (binding_id, knowledge_id, version)
    );
    ALTER TABLE work_target ADD COLUMN entries TEXT;   -- JSON: a knowledge re-check's open entries (id, version, …)
    ALTER TABLE backup ADD COLUMN seen TEXT;           -- JSON: the binding's knowledge_seen rows then; NULL: older

    -- Models published before this record: every entry whose current version is older than the start of the
    -- attempt that published them counts as seen, and what that attempt applied itself (not what came with a
    -- copied model, nor what a later attempt that failed applied) at its current version as applied.
    INSERT OR IGNORE INTO knowledge_seen (binding_id, knowledge_id, version, how, product_revision_id, family_key, at)
      SELECT b.id, k.id, k.version, 'shown', b.product_revision_id, p.family_key, a.started_at
      FROM binding b JOIN product p ON p.id = b.product_id JOIN attempt a ON a.id = b.attempt_id
      JOIN knowledge k ON k.portfolio_id = p.portfolio_id AND k.state = 'active'
        AND (k.family_key IS NULL OR k.family_key = p.family_key)
      JOIN knowledge_version v ON v.knowledge_id = k.id AND v.version = k.version
      WHERE b.state != 'deleted' AND v.created_at <= a.started_at;
    INSERT OR REPLACE INTO knowledge_seen (binding_id, knowledge_id, version, how, product_revision_id, family_key, at)
      SELECT b.id, k.id, k.version, 'applied', b.product_revision_id, p.family_key, COALESCE(u.at, a.started_at)
      FROM knowledge_use u JOIN binding b ON b.id = u.binding_id JOIN product p ON p.id = b.product_id
      JOIN attempt a ON a.id = b.attempt_id
      JOIN knowledge k ON k.id = u.knowledge_id AND k.version = u.version AND k.state = 'active'
      WHERE b.state != 'deleted' AND u.inherited = 0 AND u.attempt_id = b.attempt_id;
    """,
    # What a pre-check said of a model's open knowledge entries (knowledge_precheck.py), for the state it read, and
    # the journal of its requests.
    """
    CREATE TABLE knowledge_precheck (        -- an entry stays open unless a person leaves its model out
      binding_id TEXT NOT NULL,
      knowledge_id TEXT NOT NULL,
      version INTEGER NOT NULL,
      result TEXT NOT NULL CHECK (result IN ('needs_work','satisfied','not_applicable','unclear')),
      reason TEXT,
      model TEXT NOT NULL,                  -- the language model that answered
      fingerprint TEXT NOT NULL,            -- the model hash it was given for; another state, and it no longer holds
      product_revision_id TEXT NOT NULL,
      family_key TEXT,
      at TEXT NOT NULL,
      PRIMARY KEY (binding_id, knowledge_id, version)
    );
    CREATE TABLE precheck_ledger (           -- one row per provider request of a pre-check
      request_id TEXT PRIMARY KEY,
      work_order_id TEXT NOT NULL,
      portfolio_id TEXT NOT NULL,
      model TEXT NOT NULL,
      cost_usd REAL NOT NULL DEFAULT 0,     -- 0 when the provider named no cost
      prompt INTEGER NOT NULL DEFAULT 0,
      cached INTEGER NOT NULL DEFAULT 0,
      completion INTEGER NOT NULL DEFAULT 0,
      at TEXT NOT NULL
    );
    CREATE INDEX precheck_ledger_order ON precheck_ledger(work_order_id);
    """,
    # 15 — contradictions in the knowledge base that the workers of a re-check named (knowledge_conflicts.py).
    """
    CREATE TABLE knowledge_conflict (        -- a model's worker could not follow an entry, for what it contradicts
      binding_id TEXT NOT NULL,
      knowledge_id TEXT NOT NULL,           -- the entry answered "unclear", at this version
      version INTEGER NOT NULL,
      other TEXT NOT NULL,                  -- what it contradicts: 'K-0005', 'profile: boundary', 'rule R3'
      other_version INTEGER,                -- of an entry, then
      other_value TEXT,                     -- JSON: what the setting or the rule said then
      reason TEXT,                          -- the worker's one sentence
      task_id TEXT,
      attempt_id TEXT,
      product_revision_id TEXT NOT NULL,    -- the product data and the family it was answered under
      family_key TEXT,
      at TEXT NOT NULL,
      closed_at TEXT,                       -- NULL: open, and the entry stays back from this model
      closed_by TEXT CHECK (closed_by IN ('changed','person','answered')),
      note TEXT,                            -- a person's: how the two go together
      PRIMARY KEY (binding_id, knowledge_id, version, other)
    );
    CREATE INDEX knowledge_conflict_entry ON knowledge_conflict(knowledge_id, closed_at);
    CREATE INDEX knowledge_conflict_other ON knowledge_conflict(other);
    """,
    # 16 — an entry can count as seen by the pre-check's verdict (knowledge_precheck.py), for the model hash it read.
    # SQLite changes no CHECK in place, so the table is written anew.
    """
    CREATE TABLE knowledge_seen_new (
      binding_id TEXT NOT NULL,
      knowledge_id TEXT NOT NULL,
      version INTEGER NOT NULL,
      how TEXT NOT NULL CHECK (how IN ('shown','applied','satisfied','not_applicable','precheck')),
      reason TEXT,
      task_id TEXT,
      attempt_id TEXT,
      product_revision_id TEXT NOT NULL,
      family_key TEXT,
      at TEXT NOT NULL,
      fingerprint TEXT,                     -- 'precheck' only: the model hash the verdict was given for
      PRIMARY KEY (binding_id, knowledge_id, version)
    );
    INSERT INTO knowledge_seen_new (binding_id, knowledge_id, version, how, reason, task_id, attempt_id,
        product_revision_id, family_key, at)
      SELECT binding_id, knowledge_id, version, how, reason, task_id, attempt_id, product_revision_id, family_key, at
      FROM knowledge_seen;
    DROP TABLE knowledge_seen;
    ALTER TABLE knowledge_seen_new RENAME TO knowledge_seen;
    """,
    # 17 — what a product list delivers that no language model may see (confidential.py): never part of a product.
    """
    CREATE TABLE confidential_value (
      product_id TEXT NOT NULL REFERENCES product(id),
      item TEXT NOT NULL,                   -- 'revenue', 'units', or 'column:<label>' for a private column
      number REAL,                          -- of a sales figure
      text TEXT,                            -- its currency or unit; a private column's cell
      snapshot_id TEXT NOT NULL,            -- the delivery it came with
      PRIMARY KEY (product_id, item)
    );
    """,
    # 18 — versions of a portfolio: its whole state under a name, saved by a person (versions.py). A model's content
    # stands once per content, whichever versions hold it.
    """
    CREATE TABLE portfolio_version (
      id TEXT PRIMARY KEY,
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      name TEXT NOT NULL,
      note TEXT NOT NULL DEFAULT '',
      created_at TEXT NOT NULL,
      program TEXT NOT NULL,                -- the version of PrismLCA that saved it
      profile_revision_id TEXT,             -- the portfolio's profile and rules then
      rule_revision_id TEXT,
      methods TEXT NOT NULL,                -- JSON: the indicators' keys in the order they were shown
      lead TEXT,                            -- the lead indicator's key
      counts TEXT NOT NULL                  -- JSON: products by the state they stood at
    );
    CREATE UNIQUE INDEX portfolio_version_name ON portfolio_version(portfolio_id, lower(name));

    CREATE TABLE portfolio_version_model (  -- a model's content (engine/model_archive.py)
      key TEXT PRIMARY KEY,
      data BLOB NOT NULL
    );

    CREATE TABLE portfolio_version_item (   -- a product as it stood; never changed but by a column withdrawn later
      version_id TEXT NOT NULL REFERENCES portfolio_version(id),
      product_id TEXT NOT NULL REFERENCES product(id),
      revision_id TEXT,                     -- its product data then: referred to, so a withdrawn column goes here too
      delivery TEXT NOT NULL,
      family TEXT,
      place TEXT,                           -- JSON: its path in the tree
      state TEXT NOT NULL,                  -- in the words of the results table
      stale_reason TEXT,
      why_empty TEXT,                       -- why it has no result
      model TEXT,
      model_key TEXT REFERENCES portfolio_version_model(key),
      content TEXT,                         -- a digest of what was modelled
      calculated TEXT,                      -- 'current', 'earlier' (changed since) or 'unknown'
      built_revision_id TEXT,               -- the product data the model was built on
      profile_revision_id TEXT,             -- what its results were calculated against
      rule_revision_id TEXT,
      background TEXT,                      -- JSON: the background database, and its release when that is certain
      accepted_at TEXT,
      reference TEXT,                       -- JSON
      results TEXT NOT NULL,                -- JSON: by indicator key: score, unit, origin, method_hash
      assumptions TEXT NOT NULL,            -- JSON
      knowledge TEXT NOT NULL,              -- JSON: [{id, version}]
      withdrawn TEXT,                       -- JSON: the columns taken out of its product data since
      PRIMARY KEY (version_id, product_id)
    );
    CREATE INDEX portfolio_version_item_model ON portfolio_version_item(model_key);
    CREATE INDEX portfolio_version_item_revision ON portfolio_version_item(revision_id);
    CREATE INDEX portfolio_version_item_built ON portfolio_version_item(built_revision_id);
    """,
    # 19 — which folder of the model list stands for which node of a portfolio's tree (filing.py).
    """
    CREATE TABLE tree_folder (
      folder_id TEXT PRIMARY KEY,
      portfolio_id TEXT NOT NULL REFERENCES portfolio(id),
      node_id TEXT NOT NULL,                -- '' for the portfolio's own folder. No reference: an emptied node goes,
                                            --   its folder stays until the models are sorted
      parent_id TEXT,                       -- the folder it was in then: tells one that a deletion left a level
                                            --   further up from one a person moved. NULL: at the top
      given_name TEXT                       -- the name it was made with; NULL for a folder of a person's that was taken
    );
    CREATE INDEX tree_folder_portfolio ON tree_folder(portfolio_id);
    """,
    # 20 — delivered values that look wrong, beside the product data (product_doubts.py).
    """
    CREATE TABLE product_doubt (
      id TEXT PRIMARY KEY,                  -- V-…
      product_id TEXT NOT NULL REFERENCES product(id),
      field TEXT NOT NULL,                  -- a normalised field, or 'extra.<column>'
      delivered TEXT NOT NULL,              -- JSON: the value in doubt; it holds for every revision that has it
      likely TEXT NOT NULL,                 -- what the worker takes for right
      reason TEXT NOT NULL,
      state TEXT NOT NULL CHECK (state IN ('suspected','wrong','right')),
      right_value TEXT NOT NULL DEFAULT '', -- a person's, with 'wrong'; never calculated with
      attempt_id TEXT NOT NULL,             -- no reference: the doubt outlives its run's records
      created_at TEXT NOT NULL,
      judged_at TEXT,
      judged_by TEXT,
      UNIQUE (product_id, field, delivered)
    );
    """,
    # 21 — which families an entry concerns, as a language model sorted it or a person said (knowledge_families.py).
    """
    ALTER TABLE knowledge ADD COLUMN spread INTEGER NOT NULL DEFAULT 0;  -- 1: a worker's; it may concern families
                                            --   beyond family_key, the one it was written in
    UPDATE knowledge SET spread = 1 WHERE family_key IS NULL AND author_role IN ('pilot','follower');
    CREATE TABLE knowledge_family (
      knowledge_id TEXT NOT NULL,
      version INTEGER NOT NULL,
      family_key TEXT NOT NULL,             -- '*': every family, those still to come included
      concerns TEXT NOT NULL CHECK (concerns IN ('yes','no','unsure')),
      said_by TEXT NOT NULL CHECK (said_by IN ('ai','person')),
      reason TEXT,                          -- the model's one sentence, the same for all families of its answer
      model TEXT,
      at TEXT NOT NULL,
      PRIMARY KEY (knowledge_id, version, family_key)
    );
    CREATE INDEX knowledge_family_name ON knowledge_family(family_key);
    -- A "no" was said of the products the family had then: another one, or other product data, and it is asked again.
    CREATE TRIGGER knowledge_family_joined AFTER INSERT ON product WHEN NEW.family_key IS NOT NULL BEGIN
      DELETE FROM knowledge_family WHERE family_key = NEW.family_key AND concerns = 'no' AND said_by = 'ai'
        AND knowledge_id IN (SELECT id FROM knowledge WHERE portfolio_id = NEW.portfolio_id);
    END;
    CREATE TRIGGER knowledge_family_changed AFTER UPDATE OF family_key, current_revision_id ON product
      WHEN NEW.family_key IS NOT NULL AND (NEW.family_key IS NOT OLD.family_key
        OR NEW.current_revision_id IS NOT OLD.current_revision_id) BEGIN
      DELETE FROM knowledge_family WHERE family_key = NEW.family_key AND concerns = 'no' AND said_by = 'ai'
        AND knowledge_id IN (SELECT id FROM knowledge WHERE portfolio_id = NEW.portfolio_id);
    END;
    CREATE TABLE sorting_ledger (            -- one row per provider request that sorted entries
      request_id TEXT PRIMARY KEY,
      run_id TEXT,                          -- empty: asked for on the Knowledge tab, outside a run
      portfolio_id TEXT NOT NULL,
      model TEXT NOT NULL,
      cost_usd REAL NOT NULL DEFAULT 0,
      prompt INTEGER NOT NULL DEFAULT 0,
      cached INTEGER NOT NULL DEFAULT 0,
      completion INTEGER NOT NULL DEFAULT 0,
      at TEXT NOT NULL
    );
    CREATE INDEX sorting_ledger_run ON sorting_ledger(run_id);
    """,
    # 22 — which datasets an attempt's chat had opened when it ended: the reviewer of a copy, or of a model a later
    # run changes, is told what was read before (model_past.py).
    """
    ALTER TABLE attempt ADD COLUMN opened TEXT;  -- JSON: datasets, and whether the list is whole; NULL: not kept
    """,
    # 23 — product photos: the addresses lists delivered, and what was saved from them (photos.py).
    """
    CREATE TABLE product_photo (
      id TEXT PRIMARY KEY,                  -- ph-…
      product_id TEXT NOT NULL REFERENCES product(id),
      url TEXT NOT NULL,                    -- as delivered; no product data, so no revision holds it
      current INTEGER NOT NULL,             -- 1: the address of the latest delivery
      state TEXT NOT NULL CHECK (state IN ('waiting','saved','failed')),
      reason TEXT,                          -- why it failed
      sha256 TEXT,                          -- of the saved file, photos/<sha256>.jpg
      bytes INTEGER,
      width INTEGER,
      height INTEGER,
      source_sha256 TEXT,                   -- of what the server sent, before it was encoded anew
      source_type TEXT,
      delivered_at TEXT NOT NULL,
      fetched_at TEXT,
      UNIQUE (product_id, url)
    );
    """,
    # 24 — an entry a work order's worker was only shown is open again: the order may have told it to change nothing
    # else (knowledge_seen.py). What it applied stays closed, and so does what the model had seen before the order, as
    # the backup taken then says. The backups' own copies of the record lose the same rows: a restore puts them back.
    """
    CREATE TEMP TABLE order_task AS
      SELECT t.id FROM task t JOIN run r ON r.id = t.run_id JOIN work_order w ON w.id = r.work_order_id
      WHERE w.origin != 'knowledge';
    CREATE TEMP TABLE seen_before AS
      SELECT b.task_id || '/' || json_extract(j.value, '$.knowledge_id') || '/' || json_extract(j.value, '$.version') AS key
      FROM backup b, json_each(b.seen) j
      WHERE b.kind = 'before_task' AND b.seen IS NOT NULL AND json_extract(j.value, '$.how') != 'precheck'
        -- what an earlier order alone showed is no evidence either
        AND NOT (json_extract(j.value, '$.how') = 'shown'
          AND COALESCE(json_extract(j.value, '$.task_id'), '') IN (SELECT id FROM order_task));
    DELETE FROM knowledge_seen WHERE how = 'shown' AND task_id IN (SELECT id FROM order_task)
      AND task_id || '/' || knowledge_id || '/' || version NOT IN (SELECT key FROM seen_before);
    UPDATE backup SET seen = (
      SELECT json_group_array(json(j.value)) FROM json_each(backup.seen) j
      WHERE NOT (json_extract(j.value, '$.how') = 'shown'
        AND COALESCE(json_extract(j.value, '$.task_id'), '') IN (SELECT id FROM order_task)
        AND json_extract(j.value, '$.task_id') || '/' || json_extract(j.value, '$.knowledge_id') || '/'
          || json_extract(j.value, '$.version') NOT IN (SELECT key FROM seen_before)))
      WHERE seen IS NOT NULL;
    DROP TABLE order_task;
    DROP TABLE seen_before;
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
