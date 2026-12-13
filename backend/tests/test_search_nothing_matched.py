"""What a background search says when not one word of the query came back (search/service.py `_respond`).

The search always returns its nearest neighbours, so the answer has to say in words when they are only that.
With short words ("honey", "aloe vera") every signal used to stay silent, or the one that spoke said the words
were "spread over different datasets", of which no dataset carried any. Invented datasets, a hashing index.
"""
from __future__ import annotations

import uuid

from prism_lca.engine.backgrounds import common
from prism_lca.engine.bootstrap import get_bd

NAMES = ["market for hay", "market for whey", "market for avocado", "market for sugar, from sugar beet",
         "market for oil, from seed"]


def _indexed(client, token) -> str:
    bd = get_bd()
    db = "none-" + uuid.uuid4().hex[:6]
    bd.Database(db).write({
        (db, f"c{i}"): {"name": name, "reference product": name.removeprefix("market for "), "location": "GLO",
                        "unit": "kilogram", "exchanges": [{"input": (db, f"c{i}"), "amount": 1.0, "type": "production"}]}
        for i, name in enumerate(NAMES)
    })
    bd.databases[db][common.COMPLETE_KEY] = True
    bd.databases.flush()
    assert client.post("/api/v1/search/index", json={"database": db}, headers=token).status_code == 200
    return db


def _search(client, token, db, query) -> dict:
    r = client.post("/api/v1/search/activities", json={"query": query, "database": db, "limit": 5}, headers=token)
    assert r.status_code == 200, r.text
    return r.json()


def test_a_query_none_of_whose_words_came_back_says_so_and_says_nothing_of_a_spread(client, token, project):
    db = _indexed(client, token)
    honey = _search(client, token, db, "honey")
    assert honey["best_match_words"] == "0 of 1"
    assert honey["terms_not_in_results"] == ["honey"]
    assert honey["proxy_warning"].startswith("No result's name or reference product contains: 'honey'.")

    aloe = _search(client, token, db, "aloe vera")
    assert aloe["best_match_words"] == "0 of 2"
    assert aloe["terms_not_in_results"] == ["aloe", "vera"]
    assert "'aloe', 'vera'" in aloe["proxy_warning"]
    assert "split_match_warning" not in aloe

    # Half of the query in the best hit is a spread, and short words stay below the length filter there.
    syrup = _search(client, token, db, "sugar syrup")
    assert syrup["best_match_words"] == "1 of 2"
    assert syrup["terms_not_in_results"] == []
    assert "spread over different datasets" in syrup["split_match_warning"]
