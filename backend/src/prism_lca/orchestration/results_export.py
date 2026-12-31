"""The export contract of a portfolio's results: which columns a results file has, in which order, what each
holds, and how CSV and XLSX carry them.

Two layouts share one contract version. **long**: one row per product and indicator, the layout a script
reads; a product without any result has one row with the indicator empty and the reason, never a zero.
**wide**: one row per product with one column per indicator after the fixed columns, the layout a person reads.

**Changing the contract.** A new column is appended at the end of its list (in the wide layout at the end of the
fixed columns, before the indicator columns) and ``CONTRACT_VERSION`` goes up by one. Renaming, removing or
reordering a column breaks every script that reads these files; the tests spell both lists out literally.

**Where the version travels.** The first column of every row is ``contract_version``. A CSV reader, a
spreadsheet import and a data-frame library all see it as an ordinary column — no comment line or second header
row for a parser to trip over — and a script can check it on any row, also of a file someone has cut down. The
XLSX adds a sheet "Contract" with the version, the layout, the portfolio and the time of export, and a sheet
"Columns" with each column's meaning and, for the wide layout, each indicator column's method. The route's answer carries the version too.

**Size.** A sheet holds 1,048,576 rows and 16,384 columns; a larger export is refused with the way out (CSV,
or the wide layout) instead of a file a spreadsheet cannot open. The XLSX is written row by row (write-only).
"""
from __future__ import annotations

import base64
import io
import json

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell

from prism_lca.engine import export as export_engine
from prism_lca.engine._store import now_iso
from prism_lca.engine.workbooks import MAX_COLUMNS, MAX_ROWS, text_cell
from prism_lca.errors import PrismError
from prism_lca.orchestration import results, scoring, store
from prism_lca.orchestration.portfolios import check_portfolio

CONTRACT_VERSION = 4
LAYOUTS = ("long", "wide")
FORMATS = ("xlsx", "csv")
XLSX_MIME = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

#: What each column holds. The two layouts below are built from these names; a new one is described here.
MEANING = {
    "contract_version": "Version of this column list; it goes up whenever a column is appended.",
    "product_id": "The product's id in PrismLCA; stays the same across imports.",
    "product_key": "The product's key in its source (article number or composite key).",
    "product_name": "The product's name in its current product data.",
    "family": "The product family; empty without one.",
    "status": "accepted, needs_review or stale for a published model; otherwise incomplete, not_built, "
              "needs_attention or deferred, and the row has no values.",
    "model": "The model's name in the workspace.",
    "model_fingerprint": "The fingerprint of the model state that was checked and published.",
    "product_revision_id": "The product data revision the model was built from.",
    "profile_revision": "The number of the profile revision the results were calculated against.",
    "background": "The background database of that profile revision.",
    "reference_amount": "The amount of the model's reference the results are for.",
    "reference_unit": "The unit of that amount.",
    "reference_name": "The model's reference product.",
    "indicator_key": "The method as a JSON array of its name parts; the key to join on.",
    "indicator": "The method's name parts joined with ' › '.",
    "value": "The result for the reference amount; empty when there is none (see note), never zero for none.",
    "unit": "The unit of the value.",
    "value_per_quantity": "The value per kg, l, m² or m of product, where the product data or the reference give "
                          "one, in that order; per counted unit (a wash load, a roll) where the product data declare "
                          "the content only as a count.",
    "quantity_basis": "kg, l, m², m, or the counted unit as the product data write it (Wl, St): what "
                      "value_per_quantity is per.",
    "value_origin": "accepted: what a person accepted; published: what the model was published with.",
    "accepted_at": "When the values were accepted (UTC, ISO 8601); empty unless accepted.",
    "accepted_by": "Who accepted them.",
    "run_id": "The run whose task produced the model's current state.",
    "task_id": "That task: the build, or a later maintenance task that changed the model.",
    "review_light": "The review light when exported: red, yellow or green.",
    "review_priority": "The review priority when exported (0–100); higher is looked at first.",
    "worker_score": "The worker's own score of its model (0–100).",
    "note": "Why a value, its value_per_quantity or the whole product is empty.",
    "after_build": "Empty for a model as a run built it. For one given back to review without a run (its indicators "
                   "changed, or it was edited outside a run): what had changed since a run built it, '; ' between "
                   "the changes.",
    "supplier_value": "The value the customer delivered for this product as a reference; empty without one. In the "
                      "long layout only on the row of its indicator.",
    "supplier_unit": "The unit of the supplier value.",
    "supplier_per": "What the supplier value is per: piece (one product as sold), kg, l, m², m or a counted unit.",
    "supplier_indicator_key": "The indicator the supplier value is for, as in indicator_key.",
    "supplier_boundary": "The system boundary the supplier gave for the value; empty when not known.",
    "supplier_tolerance": "How far from the supplier value a result may be without counting in the review priority, as "
                          "a factor either way.",
    "supplier_source": "Where the supplier value comes from.",
    "worker_concerns": "What the model's worker wants the person deciding on it to know, one sentence each, ' | ' "
                       "between them; empty when it named nothing.",
}
#: The supplier value's columns, near the end of both layouts.
SUPPLIER_COLUMNS = ["supplier_value", "supplier_unit", "supplier_per", "supplier_indicator_key", "supplier_boundary",
                    "supplier_tolerance", "supplier_source"]

#: One row per product and indicator.
LONG_COLUMNS = [
    "contract_version", "product_id", "product_key", "product_name", "family", "status", "model",
    "model_fingerprint", "product_revision_id", "profile_revision", "background", "reference_amount",
    "reference_unit", "reference_name", "indicator_key", "indicator", "value", "unit", "value_per_quantity",
    "quantity_basis", "value_origin", "accepted_at", "accepted_by", "run_id", "task_id", "review_light",
    "review_priority", "worker_score", "note", "after_build", *SUPPLIER_COLUMNS, "worker_concerns",
]
#: One row per product; one column per indicator follows these, headed "<indicator> [<unit>]".
WIDE_COLUMNS = [
    "contract_version", "product_id", "product_key", "product_name", "family", "status", "model",
    "model_fingerprint", "product_revision_id", "profile_revision", "background", "reference_amount",
    "reference_unit", "reference_name", "value_origin", "accepted_at", "accepted_by", "run_id", "task_id",
    "review_light", "review_priority", "worker_score", "note", "after_build", *SUPPLIER_COLUMNS, "worker_concerns",
]


def _supplier(e: dict) -> dict:
    sv = e.get("supplier") or {}
    return {"supplier_value": sv.get("value"), "supplier_unit": sv.get("unit") or "", "supplier_per": sv.get("per") or "",
            "supplier_indicator_key": sv.get("method_key") or "", "supplier_boundary": sv.get("boundary") or "",
            "supplier_tolerance": sv.get("tolerance"), "supplier_source": sv.get("source") or ""}


def status(e: dict) -> str:
    """The product's status in the contract's words."""
    if e["kind"] == "attention":
        return "needs_attention"
    if e["kind"] == "deferred":
        return "deferred"
    return e.get("state") or "not_built"


def _product(e: dict) -> dict:
    """The columns of a product that every one of its rows repeats."""
    published = e["kind"] == "published"
    ref = e.get("reference_parts") or {}
    origin = next(iter(e["values"].values()))["origin"] if e["values"] else ""
    return {
        "contract_version": CONTRACT_VERSION, "product_id": e["product_id"], "product_key": e["key"],
        "product_name": e["name"] or "", "family": e["family"] or "", "status": status(e),
        "model": e.get("model") or "", "model_fingerprint": (e.get("fingerprint") or "") if published else "",
        "product_revision_id": (e.get("product_revision_id") or "") if published else "",
        "profile_revision": e.get("profile_revision") if published else None,
        "background": (e.get("background") or "") if published else "",
        "reference_amount": ref.get("amount"), "reference_unit": ref.get("unit") or "",
        "reference_name": ref.get("name") or ref.get("code") or "", "value_origin": origin,
        "accepted_at": (e.get("accepted_at") or "") if origin == "accepted" else "",
        "accepted_by": (e.get("accepted_by") or "") if origin == "accepted" else "",
        "run_id": (e.get("run_id") or "") if published else "", "task_id": (e.get("task_id") or "") if published else "",
        "review_light": e.get("light") or "", "review_priority": e.get("priority"), "worker_score": e.get("self_score"),
        "note": "" if e["values"] else results.why_empty(e),
        "after_build": "; ".join((e.get("after_build") or {}).get("changes") or []) if published else "",
        "worker_concerns": " | ".join(e.get("concerns") or []),
    } | _supplier(e)


def long_rows(g: dict) -> list[list]:
    """Every product with every indicator of the portfolio, so each product has as many rows as there are
    indicators and a pivot or join finds them all; one row each when the portfolio has no indicator yet. A supplier
    value filed under an indicator the profile does not tick (any more) gets a row of its own."""
    out = []
    for e in results.ordered(g["entries"]):
        base = _product(e)
        keys = list(g["methods"])
        filed = base["supplier_indicator_key"]
        if filed and filed not in keys:
            keys.append(filed)
        for key in keys or [None]:
            v = e["values"].get(key) if key else None
            score = v.get("score") if v else None
            per, basis = scoring.per_quantity(score, e.get("quantity"), e.get("reference_parts")) if v else (None, None)
            note = (e.get("quantity_doubt") or "") if score is not None else "No finite result." if v else \
                "The profile does not tick this indicator; only the supplier value is filed under it." \
                if key and key not in g["methods"] else results.why_empty(e)
            row = base | {
                "indicator_key": key or "", "indicator": " › ".join(json.loads(key)) if key else "",
                "value": score, "unit": (v or {}).get("unit") or "", "value_per_quantity": per,
                "quantity_basis": basis or "", "note": note,
            }
            if base["supplier_indicator_key"] != (key or ""):
                row |= {c: None if c in ("supplier_value", "supplier_tolerance") else "" for c in SUPPLIER_COLUMNS}
            out.append([row[c] for c in LONG_COLUMNS])
    return out


def _units(g: dict) -> dict[str, list[str]]:
    """Each indicator's units as its values give them: one, unless a method changed between publications."""
    units: dict[str, list[str]] = {}
    for e in g["entries"]:
        for key, v in e["values"].items():
            if v.get("unit") and v["unit"] not in units.setdefault(key, []):
                units[key].append(v["unit"])
    return units


def wide_header(g: dict) -> list[str]:
    """The wide layout's header, each indicator with its unit. A column holds one unit and its cells carry none,
    so an indicator with values in more than one unit is refused here; the long layout keeps each row's own."""
    units = _units(g)
    names = [" › ".join(json.loads(k)) for k in g["methods"]]
    for n, k in zip(names, g["methods"], strict=True):
        if len(units.get(k) or []) > 1:
            raise PrismError(
                f"The values of {n} come in more than one unit ({', '.join(units[k])}), and a column of the wide "
                "layout holds one.", code="export_mixed_units", status_code=409,
                hint="Export in the long layout, where each row names its unit.")
    return WIDE_COLUMNS + [f"{n} [{units[k][0]}]" if units.get(k) else n
                           for n, k in zip(names, g["methods"], strict=True)]


def wide_rows(g: dict) -> list[list]:
    out = []
    for e in results.ordered(g["entries"]):
        base = _product(e)
        out.append([base[c] for c in WIDE_COLUMNS] + [(e["values"].get(k) or {}).get("score") for k in g["methods"]])
    return out


def row_count(g: dict, layout: str) -> int:
    return len(g["entries"]) * (max(1, len(g["methods"])) if layout == "long" else 1)


def check_sheet(header: list[str], rows: int, layout: str) -> None:
    """Refuses what a spreadsheet sheet cannot hold, before a row is written."""
    if rows + 1 > MAX_ROWS:
        raise PrismError(
            f"These results make {rows:,} rows in the {layout} layout; a spreadsheet sheet holds {MAX_ROWS - 1:,} "
            "below its header.", code="export_too_large", status_code=413,
            hint="Export them as CSV, which has no row limit, or choose the wide layout (one row per product).")
    if len(header) > MAX_COLUMNS:
        raise PrismError(
            f"These results make {len(header):,} columns; a spreadsheet sheet holds {MAX_COLUMNS:,}.",
            code="export_too_large", status_code=413, hint="Export them as CSV, or in the long layout.")


def append_row(ws, values: list) -> None:  # noqa: ANN001 - openpyxl write-only worksheet
    """A row of a write-only sheet, text kept as text. Only text openpyxl would read otherwise — a formula starts
    with "=", an error value with "#" — becomes a cell object: one for every value costs a third more time."""
    ws.append([text_cell(WriteOnlyCell(ws, value=v)) if isinstance(v, str) and v[:1] in ("=", "#") else v
               for v in values])


def _contract_sheet(wb: Workbook, layout: str, header: list[str], g: dict, portfolio: str, exported_at: str,
                    rows: int) -> None:
    """Two sheets after the results: "Contract" with one name and value per row, "Columns" with what each column
    holds — apart, so a script reading either finds each name once."""
    ws = wb.create_sheet("Contract")
    for line in (["contract", "PrismLCA orchestration results"], ["contract_version", CONTRACT_VERSION],
                 ["layout", layout], ["portfolio", portfolio], ["exported_at", exported_at], ["rows", rows]):
        append_row(ws, line)
    ws = wb.create_sheet("Columns")
    append_row(ws, ["column", "meaning", "indicator_key"])
    for name in WIDE_COLUMNS if layout == "wide" else LONG_COLUMNS:
        append_row(ws, [name, MEANING[name], ""])
    if layout == "wide":
        for name, key in zip(header[len(WIDE_COLUMNS):], g["methods"], strict=True):
            append_row(ws, [name, "The value of this indicator for the reference amount; empty when there is none.", key])


def to_xlsx(layout: str, header: list[str], rows: list[list], g: dict, portfolio: str, exported_at: str) -> bytes:
    check_sheet(header, len(rows), layout)
    wb = Workbook(write_only=True)
    ws = wb.create_sheet("Results")
    append_row(ws, header)
    for row in rows:
        append_row(ws, row)
    _contract_sheet(wb, layout, header, g, portfolio, exported_at, len(rows))
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_file(portfolio_id: str, fmt: str, layout: str = "long") -> dict:
    """The export as a file to hand to the person: ``{filename, base64, mime, contract_version, layout, rows}``."""
    if fmt not in FORMATS or layout not in LAYOUTS:
        raise PrismError("The export is written as xlsx or csv, in the long or wide layout.", code="export_invalid")
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found",
                             status_code=404)
        name = check_portfolio(conn, portfolio_id)["name"]
        g = results.gather(conn, portfolio_id)
    header = LONG_COLUMNS if layout == "long" else wide_header(g)
    if fmt == "xlsx":
        check_sheet(header, row_count(g, layout), layout)
    rows = long_rows(g) if layout == "long" else wide_rows(g)
    exported_at = now_iso()
    stem = "".join(c if c.isalnum() or c in "-_ " else "_" for c in (name or "portfolio")).strip()[:80] or "portfolio"
    stem = f"{stem} results {layout} {exported_at[:10]}"
    if fmt == "xlsx":
        data, mime = to_xlsx(layout, header, rows, g, name, exported_at), XLSX_MIME
    else:
        data, mime = export_engine.rows_to_csv(header, rows).encode("utf-8"), "text/csv"
    return {"filename": f"{stem}.{fmt}", "base64": base64.b64encode(data).decode("ascii"), "mime": mime,
            "contract_version": CONTRACT_VERSION, "layout": layout, "rows": len(rows)}
