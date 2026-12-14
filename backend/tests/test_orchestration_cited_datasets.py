"""The datasets a knowledge entry cites by code, by name: one name for a code that names one dataset, none for a
code that names different datasets in different databases, and the code left as it is where nothing names it."""
from __future__ import annotations

import sqlite3

from prism_lca.orchestration import cited_datasets

GLYCERINE = "277e4bda8555d41bdd04d99f78083c7c"
TWICE = "5b4cafce9248810a07047823753425a0"
IN_DB = "8d2ebc01bb260a7e6e86df9b51de8280"
NOWHERE = "ffffffffffffffffffffffffffffffff"


def _index() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    conn.execute("CREATE TABLE idx_input (input_db TEXT, input_code TEXT, input_name TEXT, input_location TEXT)")
    conn.executemany("INSERT INTO idx_input VALUES (?, ?, ?, ?)", [
        ("ei", GLYCERINE, "market for glycerine", "RER"),
        ("ei", GLYCERINE, "market for glycerine", "RER"),
        ("ei", TWICE, "market for tap water", "CH"),
        ("other", TWICE, "tap water production", "RER"),
    ])
    return conn


def test_a_code_is_named_only_where_it_names_one_dataset(monkeypatch):
    in_databases = {("ei", IN_DB): ("market for chemical, organic", "GLO"),
                    ("ei", GLYCERINE): ("market for glycerine", "RER")}
    monkeypatch.setattr(cited_datasets, "_from_databases", lambda codes: in_databases)
    found = cited_datasets.names(_index(), [GLYCERINE, TWICE, IN_DB, NOWHERE])
    assert found == {GLYCERINE: {"name": "market for glycerine", "location": "RER"},
                     IN_DB: {"name": "market for chemical, organic", "location": "GLO"}}


def test_a_code_a_model_links_and_another_database_names_differently_stays_a_code(monkeypatch):
    in_databases = {("ei", GLYCERINE): ("market for glycerine", "RER"),
                    ("bafu", GLYCERINE): ("glycerine, at plant", "CH")}
    monkeypatch.setattr(cited_datasets, "_from_databases", lambda codes: in_databases)
    assert cited_datasets.names(_index(), [GLYCERINE]) == {}


def test_the_index_answers_where_the_databases_cannot_be_read(monkeypatch):
    monkeypatch.setattr(cited_datasets, "_from_databases", lambda codes: {})
    assert cited_datasets.names(_index(), [GLYCERINE]) == {
        GLYCERINE: {"name": "market for glycerine", "location": "RER"}}


def test_two_models_indexed_apart_leave_a_code_open_until_the_database_settles_it(monkeypatch):
    conn = _index()
    conn.execute("INSERT INTO idx_input VALUES ('ei', ?, 'market for glycerine, refined', 'RER')", (GLYCERINE,))
    monkeypatch.setattr(cited_datasets, "_from_databases", lambda codes: {})
    assert cited_datasets.names(conn, [GLYCERINE]) == {}
    now = {("ei", GLYCERINE): ("market for glycerine, refined", "RER")}
    monkeypatch.setattr(cited_datasets, "_from_databases", lambda codes: now)
    assert cited_datasets.names(conn, [GLYCERINE]) == {
        GLYCERINE: {"name": "market for glycerine, refined", "location": "RER"}}


def test_each_entry_gets_the_codes_its_own_text_cites(monkeypatch):
    monkeypatch.setattr(cited_datasets, "_from_databases", lambda codes: {})
    entries = [{"statement": f"glycerine ({GLYCERINE})", "basis": None},
               {"statement": "no codes here", "basis": f"see {TWICE}"}]
    cited_datasets.with_names(_index(), entries)
    assert entries[0]["datasets"] == {GLYCERINE: {"name": "market for glycerine", "location": "RER"}}
    assert entries[1]["datasets"] == {}
