"""A whole database is read in slices, and a write gets in between any two of them."""
from __future__ import annotations

import sqlite3
import uuid
from pathlib import Path

import pytest

from prism_lca.engine import inventory_slices, model
from prism_lca.engine.bootstrap import get_bd
from prism_lca.search import identifiers, market_vectors
from prism_lca.search.variants import QueryVariants


@pytest.fixture
def background(project) -> str:
    """Seven products with a market each, every market buying from two of them."""
    bd = get_bd()
    name = "bg-" + uuid.uuid4().hex[:6]

    def act(code, title, product, inputs=()):
        exchanges = [{"input": (name, code), "amount": 1.0, "type": "production", "CAS number": "7664-93-9"}]
        exchanges += [{"input": (name, c), "amount": a, "type": "technosphere"} for c, a in inputs]
        return {"name": title, "reference product": product, "location": "GLO", "unit": "kilogram",
                "synonyms": [f"syn {code}"], "exchanges": exchanges}

    rows = {(name, f"p{i}"): act(f"p{i}", f"production {i}", "acid") for i in range(7)}
    rows |= {(name, f"m{i}"): act(f"m{i}", f"market {i}", "acid", [(f"p{i}", 0.7), (f"p{(i + 1) % 7}", 0.3)])
             for i in range(7)}
    bd.Database(name).write(rows)
    return name


def _file() -> Path:
    return Path(get_bd().projects.dir) / "lci" / "databases.db"


def _write_now() -> None:
    """A write that does not wait: refused as "database is locked" while any read is under way."""
    con = sqlite3.connect(_file(), timeout=0)
    try:
        con.execute("update activitydataset set location = location where id = (select min(id) from activitydataset)")
        con.commit()
    finally:
        con.close()


@pytest.mark.parametrize("size", [1, 2, 7, 14, 5_000])
def test_slices_give_every_row_once_in_the_order_of_one_read(background, monkeypatch, size):
    monkeypatch.setattr(inventory_slices, "SLICE", size)
    con = sqlite3.connect(_file())
    try:
        whole = con.execute("select output_code, input_code, type from exchangedataset where output_database = ? "
                            "order by output_code, id", (background,)).fetchall()
        got = list(inventory_slices.exchange_rows(con, background, "output_code, input_code, type"))
        assert got == whole and len(got) == 28
        codes = [c for (c,) in inventory_slices.activity_rows(con, background, "code")]
        assert codes == sorted(codes) and len(codes) == 14
    finally:
        con.close()
    assert [a["code"] for a in inventory_slices.activities(background)] == codes
    assert list(inventory_slices.activities("no such database")) == []


def test_one_long_read_does_keep_a_write_out(background):
    """The reason for the slices, and the proof that `_write_now` notices a read under way."""
    con = sqlite3.connect(_file())
    try:
        read = con.execute("select data from exchangedataset")
        next(read)
        with pytest.raises(sqlite3.OperationalError, match="locked"):
            _write_now()
    finally:
        con.close()


def _reads(name: str):
    codes = {f"m{i}" for i in range(7)}
    return {
        "suppliers": lambda: market_vectors.suppliers(_file(), name, codes),
        "synonyms": lambda: QueryVariants.rows(_file(), name),
        "identifiers": lambda: identifiers._read(_file(), name, {f"p{i}": i for i in range(7)}),
        "vocabulary": model._scan_vocab,
    }


@pytest.mark.parametrize("reader", ["suppliers", "synonyms", "identifiers", "vocabulary"])
def test_the_long_reads_let_a_write_in_between_their_rows(background, monkeypatch, reader):
    monkeypatch.setattr(model, "is_read_only", lambda name: name == background)
    expected = _reads(background)[reader]()
    monkeypatch.setattr(inventory_slices, "SLICE", 3)
    written = 0

    def writing_between(rows):
        def read(*args):
            nonlocal written
            for row in rows(*args):
                _write_now()
                written += 1
                yield row
        return read

    for name in ("activity_rows", "exchange_rows", "activities"):
        monkeypatch.setattr(inventory_slices, name, writing_between(getattr(inventory_slices, name)))
    assert _reads(background)[reader]() == expected and expected
    assert written >= 14
