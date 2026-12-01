"""Which sources a report can put in its bibliography — collected from the data snapshot.

Extracted from ``report_render`` because two modules need the same answer: the renderer prints the
tables, and ``report_prompts`` has to know whether they will exist so the writing brief can offer
their labels (`t-sources`, `t-web-research`). While the collectors lived in the renderer, prompts
could only reach them through a call-time import of the module that imports it back — the one real
cycle in the report family — and through two private names. Now both sides import the leaf.
"""

from __future__ import annotations

import re
from typing import Any

from prism_lca.engine.health_provenance import EUROSTAT_TABLES, PAGE_ADDRESS

#: A bare URL in a note. Stops before the punctuation that ends the sentence around it — a comment
#: reads "… (https://example.org/x)." and the closing bracket and stop are not part of the address.
_URL = re.compile(r"https?://[^\s<>\"'()\[\]]+")

#: A DOI written as one ("doi:10.1016/j.jclepro.2020.123456"), not as a link. The health check counts it
#: as a source, so the bibliography lists it, as the resolver link a reader can open.
_DOI = re.compile(r"(?<![\w/.])doi:\s*(10\.\d{4,9}/[^\s<>\"'()\[\]]+)", re.IGNORECASE)

#: Eurostat's own titles of the tables the app's Eurostat tool reads: what a bibliography row names. The
#: frontend's `main/eurostat/datasets.ts` holds the same titles, and a test keeps the two together.
EUROSTAT_TITLES = {
    "env_wasoper": "Management of waste excluding major mineral waste, by waste management operations",
    "env_wastrt": "Treatment of waste by waste category, hazardousness and waste management operations",
    "env_waspac": "Packaging waste by waste management operations",
    "env_wasmun": "Municipal waste by waste management operations",
}
assert set(EUROSTAT_TITLES) == set(EUROSTAT_TABLES), "a Eurostat table without its title"

_EUROSTAT_CODE = re.compile(r"\b(" + "|".join(EUROSTAT_TABLES) + r")\b", re.IGNORECASE)


def _address_key(address: str) -> str:
    """One source however it is written: without its scheme, a leading `www.` and a closing slash, with
    the host in lower case — `https://www.Shop.example/x/` and `shop.example/x` are the same page."""
    bare = re.sub(r"^https?://", "", address.strip(), flags=re.IGNORECASE)
    host, _, path = bare.partition("/")
    host = host.lower().removeprefix("www.")
    return f"{host}/{path}".rstrip("/")


def eurostat_table_url(code: str) -> str:
    """The table's page in Eurostat's data browser — the address a reader can open, unlike an API query."""
    return f"https://ec.europa.eu/eurostat/databrowser/view/{code}/default/table"


def eurostat_source(code: str) -> str:
    """The bibliography's name for one Eurostat table: publisher, title and the code the notes cite."""
    return f"Eurostat: {EUROSTAT_TITLES[code]} ({code})"


def _eurostat_table_of(url: str) -> str | None:
    """The table a Eurostat address points at — its data-browser page or an API query — or None."""
    if "ec.europa.eu/eurostat/" not in url.lower():
        return None
    match = _EUROSTAT_CODE.search(url)
    return match.group(1).lower() if match else None


def _scopes(data: dict[str, Any], report: dict[str, Any] | None) -> list[tuple[str, str]]:
    """The study's own texts that may cite a source, each with where it stands: the notes of its processes
    and parameters, the study notes and limitations, and — with the `report` — its chapters."""
    from prism_lca.engine.report_i18n import chapter_name

    scopes: list[tuple[str, str]] = []
    for entry in data.get("foreground") or []:
        scopes.append((str(entry.get("name") or ""), str(entry.get("description") or "")))
    for entry in data.get("parameters") or []:
        scopes.append((str(entry.get("name") or ""), str(entry.get("description") or entry.get("comment") or "")))
    study = data.get("study") or {}
    scopes.append(("", str(study.get("notes") or "")))
    for item in study.get("limitations") or []:
        scopes.append(("", str((item or {}).get("text") or "")))
    lang = str((report or {}).get("lang") or "en")
    for section in sorted((report or {}).get("sections") or [], key=lambda s: s.get("order", 0)):
        scopes.append((chapter_name(section, lang), str(section.get("text") or "")))
    return scopes


def eurostat_tables(data: dict[str, Any], report: dict[str, Any] | None = None) -> list[str]:
    """The Eurostat tables the study cites, in a fixed order — each one a row of the bibliography itself.

    A figure from the app's Eurostat tool is cited by its table code ("Eurostat env_waspac W150102, DE
    2022"), which is the form the health check accepts as a source; a URL collector never saw it, so a
    study built on Eurostat's end-of-life shares printed no Eurostat at all, or only the raw API query
    the research log had recorded. A table is a published dataset like the background database, and it
    is listed beside it, by its title, with the page a reader can open.
    """
    found = {m.group(1).lower() for _, text in _scopes(data, report) for m in _EUROSTAT_CODE.finditer(text)}
    return [code for code in EUROSTAT_TABLES if code in found]


def cited_sources(data: dict[str, Any], report: dict[str, Any] | None = None) -> list[tuple[str, str]]:
    """Every source the study cites in its own notes and chapters, deduplicated, with where it was cited.

    The bibliography lists what the *calculation* used — the background database, the method
    families, the standards. It cannot list what the study **researched**, and after a real run that is
    most of its evidence: the packaging masses, the end-of-life split rates, the dose per wash, each
    with a URL in the comment of the process or parameter it belongs to. Those comments are printed —
    in the inventory chapter and the annex table — but scattered one per row, so a reader checking the
    study's sources had to read the whole document and copy them out. A bibliography is exactly the
    place that job is done once.

    Collected from the data rather than from the finished blocks (which is how the glossary works): a
    study's sources are its sources even when the inventory chapter is set to print names only. And
    deterministic — a URL needs no model to explain it, so unlike the glossary this collector asks
    nobody and can invent nothing.

    With the `report`, the addresses its chapters cite in their own text are collected too, each under
    the chapter it stands in: a chapter that discusses the literature names its sources in the
    sentence, and a bibliography that listed the notes' addresses and not those sent the reader back
    through the prose to copy them out. An address a note already cites is one source, not two rows —
    the note comes first, because that is where the figure it backs is entered.
    """
    seen: dict[str, str] = {}
    keys: set[str] = set()

    def add(address: str, where: str) -> None:
        # A Eurostat table's address names a table the bibliography already lists by its title
        # (`eurostat_tables` reads the code out of this very text).
        key = _address_key(address)
        if key not in keys and _eurostat_table_of(address) is None:
            keys.add(key)
            seen[address] = where

    scopes = _scopes(data, report)
    for where, text in scopes:
        for match in _URL.finditer(text):
            add(match.group(0).rstrip(".,;:"), where)
    # The two other forms the health check accepts as a source — a DOI written as one and a page address
    # without its scheme — after the links, so an address also cited with its scheme keeps that form.
    for where, text in scopes:
        for match in _DOI.finditer(text):
            add("https://doi.org/" + match.group(1).rstrip(".,;:"), where)
        for match in PAGE_ADDRESS.finditer(text):
            add(match.group(0).rstrip(".,;:"), where)
    return sorted(seen.items())


def listed_sources(data: dict[str, Any], report: dict[str, Any] | None = None) -> set[str]:
    """The addresses the bibliography already prints above the research table: the cited ones and the
    pages of the cited Eurostat tables. One answer for the renderer and the brief alike."""
    cited = {url for url, _ in cited_sources(data, report)}
    return cited | {eurostat_table_url(code) for code in eurostat_tables(data, report)}


def researched_sources(data: dict[str, Any], exclude: set[str] | None = None) -> list[tuple[str, str]]:
    """The research log's sources that no note happens to cite, with the question each answered.

    The cited table lists what survived inside a comment; this lists the rest of what the build
    demonstrably consulted (`web_research`, recorded by the research tools). Measured before it
    existed: a run's 42,000-character research answer held the primary sources for the packaging mass
    and the reuse count, and an hour later the bibliography could not name either. Deduplicated
    against what the bibliography already prints (`listed_sources`) — a URL a comment already cites is
    one source, not two rows.
    """
    # Compared as `_address_key`s: a note citing `shop.example/x` and a finding citing
    # `https://shop.example/x` name one page.
    excluded = {_address_key(url) for url in exclude or set()}
    seen: dict[str, str] = {}
    keys: set[str] = set()
    for entry in data.get("web_research") or []:
        question = str(entry.get("question") or "").strip()
        for finding in entry.get("findings") or []:
            # A page the assistant or the user gave for a bill-of-materials figure is demonstrably consulted only when
            # a lookup returned or opened it; unbacked or unknown, it stays in the log and out of the bibliography.
            if finding.get("origin") and finding.get("cited_by_search") is not True:
                continue
            # The page a figure check read its verdict on was consulted as much as the finding's own.
            check = finding.get("check") if isinstance(finding.get("check"), dict) else {}
            checked = [check["source"]] if check.get("source") and check.get("status") != "not_found" else []
            for url in [*(finding.get("sources") or []), *checked]:
                url = str(url).rstrip(".,;:")
                # The Eurostat tool logs each query twice, as the table's page and as the API call that
                # fetched the slice; a reader can open neither the JSON nor one per country and year.
                table = _eurostat_table_of(url)
                if table:
                    url = eurostat_table_url(table)
                key = _address_key(url)
                if url and key not in excluded and key not in keys:
                    keys.add(key)
                    seen[url] = question[:160]
    return sorted(seen.items())


def figure_check_brief(check: dict[str, Any]) -> dict[str, Any]:
    """A finding's figure check as a report writer reads it beside the finding: the verdict, and where another
    page stated something, its figure, what that figure refers to and the page — never the leg's whole record."""
    keys = ("status", "value", "unit", "refers_to", "source", "stronger_source", "independent")
    return {k: check[k] for k in keys if check.get(k) not in (None, "")}


def research_text(data: dict[str, Any]) -> str:
    """The words of the study's research findings — what a chapter discussing the literature may quote.

    Two places hold them: the research log (`web_research`, everything the research tools recorded for
    this model) and the lookups of the chapter being judged (`looked_up`), where a writer's own
    `research_web` call sits even when recording it in the log failed. Only the findings' text and the
    engine's excerpt of the cited page are taken — never a URL, whose digits are no figure anybody
    stated — and only from a finding that names its source: research may be run allowing unsourced
    statements, and a figure nobody can be cited for is no quotation. A figure the assistant or the user gave a bill
    of materials is no research finding and is not taken.
    """
    import json

    parts: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            # A figure the assistant or the user gave a bill of materials (``origin``) is no research finding, whatever
            # page stands beside it: a derivation from dimensions names the page of the dimensions, not of the figure.
            sourced = (bool(node.get("sources")) or bool(node.get("url"))) and not node.get("origin")
            for key, value in node.items():
                if key in ("text", "excerpt") and isinstance(value, str):
                    if sourced:
                        parts.append(value)
                elif key == "check" and isinstance(value, dict):
                    # A figure check's figure, as the page it was read on states it: quotable like a finding.
                    if value.get("source"):
                        parts.extend(str(value[k]) for k in ("value", "unit", "refers_to") if value.get(k))
                elif isinstance(value, (dict, list)):
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk([entry.get("findings") for entry in data.get("web_research") or [] if isinstance(entry, dict)])
    for lookup in data.get("looked_up") or []:
        if isinstance(lookup, dict) and lookup.get("name") == "research_web":
            try:
                walk(json.loads(str(lookup.get("result") or "")))
            except ValueError:
                continue
    return " ".join(parts)
