"""What the bibliography lists of the sources the study cites — every form the health check counts as one.

Eurostat: a figure from the app's Eurostat tool is cited in its note by the table code, and the tool logs
each query as the table's page and the API call. Before, the bibliography collected URLs only: the code
never reached it, and the research table printed the JSON query beside the page, once per country and
year. A table the study cites is now a source by its title. The same gap held for a DOI written as one
and a page address without its scheme, both of which the health check accepts as a source.
"""
from __future__ import annotations

import re
from pathlib import Path

from prism_lca.engine import report_render
from prism_lca.engine.report_prompts import renders_for
from prism_lca.engine.report_sources import (
    EUROSTAT_TITLES,
    cited_sources,
    eurostat_tables,
    listed_sources,
    researched_sources,
)

PAGE = "https://ec.europa.eu/eurostat/databrowser/view/env_waspac/default/table"
API = (
    "https://ec.europa.eu/eurostat/api/dissemination/statistics/1.0/data/env_waspac"
    "?format=JSON&lang=EN&geo=DE&time=2022&waste=W150102"
)


def _logged(*queries: str) -> list[dict]:
    """The research-log entries the Eurostat tool writes: one per query, the page and the API call."""
    return [
        {
            "question": f"Eurostat end-of-life statistics: env_waspac W150102 {q}",
            "findings": [{"text": "12 values from Eurostat table env_waspac", "sources": [PAGE, API.replace("DE", q)],
                          "source_class": "official"}],
        }
        for q in queries
    ]


def _data(note: str, *queries: str) -> dict:
    return {
        "provenance": {"background": "ecoinvent 3.12 cutoff"},
        "results": [{"method": ["CML v4.8 2016", "climate change"], "method_label": "climate change"}],
        "parameters": [{"name": "eol_recycling", "description": note}],
        "web_research": _logged(*queries),
    }


def _tables(data: dict) -> dict[str, list[list[str]]]:
    blocks = report_render._references_blocks(data, "en", "References", {"lang": "en", "sections": []})
    return {b["label"]: b["rows"] for b in blocks if b.get("type") == "table"}


def test_a_table_the_notes_cite_by_its_code_is_a_row_of_the_bibliography_and_nothing_below_it():
    data = _data("Recycling of plastic packaging, Eurostat env_waspac W150102, DE 2022 (2025 target rate)", "DE", "FR")
    tables = _tables(data)
    assert [
        "Eurostat: Packaging waste by waste management operations (env_waspac)", PAGE
    ] in tables["t-references"]
    # Listed once, above: neither the page nor the API queries come back as consulted sources.
    assert "t-web-research" not in tables
    assert "t-sources" not in tables


def test_a_table_only_the_log_consulted_stays_a_consulted_source_with_one_readable_address():
    data = _data("Recycling share of plastic packaging, an assumption", "DE", "FR")
    tables = _tables(data)
    assert not any(row[0].startswith("Eurostat") for row in tables["t-references"])
    # One row for the table, however many countries were queried, and never the JSON query.
    assert tables["t-web-research"] == [[PAGE]]


def test_an_address_of_the_table_in_a_note_is_the_same_source_as_its_code():
    data = _data(f"Recycling rate from Eurostat ({API})")
    assert eurostat_tables(data) == ["env_waspac"]
    assert cited_sources(data) == []
    assert PAGE in listed_sources(data)


def test_another_eurostat_page_is_an_ordinary_cited_address():
    article = "https://ec.europa.eu/eurostat/statistics-explained/index.php?title=Packaging_waste_statistics"
    data = _data(f"Background on packaging waste ({article})")
    assert eurostat_tables(data) == []
    assert cited_sources(data) == [(article, "eol_recycling")]


def test_a_chapter_that_names_the_table_cites_it_too():
    report = {"lang": "en", "sections": [{"id": "s1", "kind": "prose", "order": 1,
                                          "text": "Municipal waste data (Eurostat env_wasmun, 2022) ..."}]}
    assert eurostat_tables({}, report) == ["env_wasmun"]


def test_the_brief_offers_the_research_table_only_when_the_document_prints_it():
    cited = _data("Eurostat env_waspac W150102, DE 2022", "DE")
    logged_only = _data("an assumption", "DE")
    section = {"id": "r", "kind": "references"}
    report = {"lang": "en", "sections": [section]}
    offered = {r["ref"] for r in renders_for(section, report, cited)}
    assert "{{ref:t-references}}" in offered and "{{ref:t-web-research}}" not in offered
    assert "{{ref:t-web-research}}" in {r["ref"] for r in renders_for(section, report, logged_only)}
    assert researched_sources(logged_only, exclude=listed_sources(logged_only, report)) == [
        (PAGE, "Eurostat end-of-life statistics: env_waspac W150102 DE")
    ]


def test_the_titles_are_the_ones_the_tool_names():
    """The bibliography names a table by the title the tool's own dataset list gives it."""
    datasets = Path(__file__).resolve().parents[2] / "frontend/src/main/eurostat/datasets.ts"
    text = datasets.read_text(encoding="utf-8")
    for code, title in EUROSTAT_TITLES.items():
        block = re.search(rf"\b{code}:\s*\{{\s*title:\s*'([^']*)'", text)
        assert block, f"{code} has no title in datasets.ts"
        assert block.group(1) == title


# --- the other two forms the health check counts as a source ------------------------------------------


def test_a_doi_and_a_page_address_without_scheme_are_cited_sources():
    data = {"parameters": [
        {"name": "dose", "description": "8 g per wash (doi:10.1016/j.jclepro.2020.123456)."},
        {"name": "mass", "description": "Bottle 24 g, kox-direct.de/garten/flasche-250"},
    ]}
    assert cited_sources(data) == [
        ("https://doi.org/10.1016/j.jclepro.2020.123456", "dose"),
        ("kox-direct.de/garten/flasche-250", "mass"),
    ]


def test_an_address_cited_with_and_without_its_scheme_is_one_source():
    data = {"parameters": [
        {"name": "a", "description": "see https://shop.example/flasche-250"},
        {"name": "b", "description": "see shop.example/flasche-250"},
    ]}
    assert cited_sources(data) == [("https://shop.example/flasche-250", "a")]


def test_units_and_ratios_are_no_page_address():
    data = {"parameters": [{"name": "x", "description": "830 kg/m3, 1.25 mm/sheet, z. B. Stahl/Holz"}]}
    assert cited_sources(data) == []


def test_a_page_cited_without_its_scheme_is_not_listed_again_as_researched():
    data = {
        "parameters": [{"name": "mass", "description": "Bottle 24 g, shop.example/flasche-250"}],
        "web_research": [{"question": "bottle mass", "findings": [
            {"text": "24 g", "sources": ["https://www.shop.example/flasche-250/"]}]}],
    }
    assert researched_sources(data, exclude=listed_sources(data)) == []
