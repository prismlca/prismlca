"""An indicator's name in the report's language (engine/report_indicator_names).

The method catalogue is English. A German report therefore said "Versauerung" in every sentence a writer
wrote and "acidification" in every caption, table row and chart axis the renderer drew under them. The
printed names now go through the same translation step as the study texts: collected as candidates,
translated by a model, stored per report, laid over the snapshot. The method path stays the identity —
pins, chart keys and staleness records never see the name — and the methods chapter prints both, so a
translated name can be traced to the method it stands for.
"""
from __future__ import annotations

from prism_lca.engine import report_indicator_names as rn
from prism_lca.engine import report_lead, report_render
from prism_lca.engine import report_translations as rtr
from prism_lca.engine import report_typst as rt
from prism_lca.engine.report_translations import source_key

CLIMATE = ("EF v3.1", "climate change", "global warming potential (GWP100)")
WATER = ("EF v3.1", "water use", "user deprivation potential")
PAIR = (CLIMATE, WATER)
GERMAN = {"climate change": "Klimawandel", "water use": "Wassernutzung"}


def path(method: tuple[str, ...]) -> str:
    return " / ".join(method)


def _lcia(*scores: float) -> dict:
    return {
        "activity": {"name": "Bottle", "database": "cmp", "code": "b"},
        "amount": 1.0,
        "results": [{"method": list(m), "unit": "u", "score": s} for m, s in zip(PAIR, scores, strict=True)],
    }


def _render(lang: str = "de", translated: bool = True) -> tuple[str, dict]:
    """A two-variant report whose ranking turns over between the two indicators."""
    report = {
        "lang": lang,
        "sections": [
            {"id": "m", "kind": "methods", "order": 0},
            {"id": "l", "kind": "lcia", "order": 1},
            {"id": "i", "kind": "interpretation_checks", "order": 2},
        ],
        "translations": {"lang": lang, "map": {source_key(k): v for k, v in GERMAN.items()}} if translated else {},
    }
    sources, info = report_render.render_sources(
        report,
        {"functional_unit": "1 bottle"},
        _lcia(2.0, 1.0),
        None,
        subjects=[
            {"label": "Baseline", "code": "b", "scenario": None, "lcia": _lcia(2.0, 1.0)},
            {"label": "Variant", "code": "b", "scenario": "s1", "lcia": _lcia(1.0, 2.0)},
        ],
        figures={f"lcia:{path(m)}": "<svg/>" for m in PAIR},
    )
    return rt.document_text(sources), info["data"]


def test_a_german_report_prints_the_translated_name_in_captions_tables_and_checks():
    main, _data = _render()
    assert "Klimawandel — Vergleich" in main and "Wassernutzung — Vergleich" in main
    assert "climate change — Vergleich" not in main
    # The trade-off sentence of the interpretation checks names the indicator the same way.
    assert "bei Klimawandel am höchsten" in main or "bei Wassernutzung am höchsten" in main


def test_the_methods_table_traces_the_name_to_the_method():
    main, _data = _render()
    # Name and full path, both — the one place the translated name meets its identity.
    assert "Klimawandel" in main and path(CLIMATE) in main
    data = {
        "results": [{"method": list(CLIMATE), "method_label": path(CLIMATE), "unit": "u"}],
        "translations": {"indicators": {path(CLIMATE): "Klimawandel"}},
    }
    blocks = report_render._methods_blocks(data, "de", "Methoden")
    table = next(b for b in blocks if b.get("type") == "table")
    assert table["rows"][0][:2] == ["Klimawandel", path(CLIMATE)]


def test_the_database_names_are_explained_once_outside_english():
    """Dataset and flow names stay as the database spells them; a German reader is told why, once."""
    data = {"results": [{"method": list(CLIMATE), "method_label": path(CLIMATE), "unit": "u"}]}
    german = report_render._methods_blocks(data, "de", "Methoden")
    english = report_render._methods_blocks(data, "en", "Methods")
    assert any("Sprache" in b.get("text", "") or "Datenbank" in b.get("text", "") for b in german if b["type"] == "prose")
    assert not [b for b in english if b["type"] == "prose"]


def test_the_name_is_a_candidate_and_the_path_stays_the_identity():
    _main, data = _render(translated=False)
    candidates = [c for c in data["translations"]["candidates"] if c.get("origin") == "indicator"]
    assert {c["text"] for c in candidates} == {"climate change", "water use"}
    # Untranslated the map holds the printed English names, keyed by path.
    assert data["translations"]["indicators"] == {path(CLIMATE): "climate change", path(WATER): "water use"}
    _main, translated = _render()
    assert translated["translations"]["indicators"][path(CLIMATE)] == "Klimawandel"
    # The identity every pin, chart key and staleness record holds is untouched.
    assert [r["method_label"] for r in translated["results"]] == [path(CLIMATE), path(WATER)]


def test_indicator_names_are_foreign_outside_english_until_answered():
    """A German or French report asks for them; an English one does not, because the catalogue is English.
    An answer that keeps the name ("PM2.5", a custom method already in German) counts as checked."""
    _main, data = _render(translated=False)
    candidates = data["translations"]["candidates"]
    german = {"lang": "de"}
    assert {c["text"] for c in rtr.foreign_open(candidates, german)} == {"climate change", "water use"}
    assert rtr.open_names(candidates, german) == 2
    assert rtr.foreign_open(candidates, {"lang": "en"}) == []
    kept = {"lang": "de", "translations": {"lang": "de", "map": {source_key("climate change"): "climate change"}}}
    assert {c["text"] for c in rtr.foreign_open(candidates, kept)} == {"water use"}


def test_a_short_path_takes_its_translated_name():
    """A two-part path is printed whole — unless the report has a name for it."""
    two = "Cumulative energy demand / energy resources: renewable, biomass"
    assert rt.short_method(two) == two
    assert rt.short_method(two, {two: "Energieressourcen: erneuerbar, Biomasse"}) == "Energieressourcen: erneuerbar, Biomasse"


def test_the_writer_reads_the_lead_by_its_printed_name():
    data = {
        "results": [{"method": list(CLIMATE), "method_label": path(CLIMATE)}, {"method": list(WATER), "method_label": path(WATER)}],
        "translations": {"indicators": {path(CLIMATE): "Klimawandel"}},
    }
    assert report_lead.named(data) == f"“Klimawandel” ({path(CLIMATE)})"
    # Without a stored name the catalogue's short name stands in, as before.
    assert rn.named({"results": data["results"]}, path(WATER)) == f"“water use” ({path(WATER)})"


def test_the_writer_lookups_are_not_rewritten_with_indicator_names():
    """`printed_names` rewrites the answers of the writer's lookups before the model reads them. Those
    answers carry method tuples — identities a later lookup is made with — so an indicator name may not
    be among the pairs, while a study text still is."""
    from prism_lca.engine import report_prompts

    _main, data = _render()
    data["translations"]["candidates"].append({"key": source_key("Wenige Umläufe"), "text": "Wenige Umläufe"})
    report = {
        "lang": "de",
        "translations": {
            "lang": "de",
            "map": {**{source_key(k): v for k, v in GERMAN.items()}, source_key("Wenige Umläufe"): "Few cycles"},
        },
    }
    pairs = report_prompts.printed_names(report, data)
    assert "climate change" not in pairs and "water use" not in pairs
    assert pairs == {"Wenige Umläufe": "Few cycles"}


def test_the_scenario_tables_name_the_indicator_and_still_match_by_path():
    """The spread and change tables of the interpretation checks print the name, and find each variant's
    score by the path — a translated name may not cost a row its numbers."""
    from prism_lca.engine import report_checks

    _main, data = _render()
    rows = report_checks.delta_rows_for(data, "de")
    assert {r[0] for r in rows} == {"Klimawandel", "Wassernutzung"}
    assert all(r[3] != "—" for r in rows)
