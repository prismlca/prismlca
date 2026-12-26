"""The assortment's footprint (assortment.py) as a file: one row per product with everything its contribution is made
of, so it can be worked out again. The XLSX adds the sums per node of the tree and what the file rests on.

It holds sales figures, so it is a file of its own: the results export (results_export.py), which people hand on,
never has them."""
from __future__ import annotations

import base64
import io
import json

from openpyxl import Workbook

from prism_lca.engine import export as export_engine
from prism_lca.engine._store import now_iso
from prism_lca.orchestration import assortment, store
from prism_lca.orchestration.results_export import XLSX_MIME, append_row, check_sheet

FORMATS = ("xlsx", "csv")
PRODUCT_COLUMNS = [
    "product_key", "product_name", "category", "family", "model_status", "value_origin", "delivery", "units_sold",
    "units_sold_unit", "indicator", "value_per_unit_sold", "footprint", "unit", "share_of_total", "revenue", "currency",
    "footprint_per_currency_unit", "quantity_sold", "quantity_unit", "footprint_per_quantity", "note",
]
NODE_COLUMNS = [
    "level", "path", "footprint", "unit", "share_of_total", "products", "products_counted", "pieces_known",
    "pieces_counted",
]


def _path(a: assortment.Assortment, node: str | None) -> str:
    return " > ".join(p["name"] for p in a.path(node or assortment.UNPLACED))


def _per(footprint: float | None, by: dict | None) -> float | None:
    return footprint / by["value"] if footprint is not None and by and by["value"] > 0 else None


def product_rows(a: assortment.Assortment) -> list[list]:
    total = assortment.summed(a.lines)["footprint"] or 0.0
    indicator = " › ".join(json.loads(a.method)) if a.method else ""
    out = []
    for x in a.lines:
        f, money, quantity = x["footprint"], x["money"], x["quantity"]
        out.append([
            x["key"], x["name"] or "", _path(a, x["node_id"]), x["family"] or "", x["state"], x["origin"] or "",
            x["delivery"] or "", x["units"], x["sales_unit"], indicator, x["per_piece"], f, a.unit or "",
            f / total if f is not None and total > 0 else None, money and money["value"], money["unit"] if money else "",
            _per(f, money), quantity and quantity["value"], quantity["unit"] if quantity else "", _per(f, quantity),
            x["why"] or ""])
    return sorted(out, key=lambda r: (r[2].lower(), r[1].lower(), r[0]))


def node_rows(a: assortment.Assortment) -> list[list]:
    whole = assortment.summed(a.lines)
    out: list[list] = []

    def add(level: int, path: str, s: dict) -> None:
        out.append([level, path, s["footprint"], a.unit or "", s["share"], s["products"], s["counted"], s["pieces"],
                    s["pieces_counted"]])

    def walk(node: str | None, level: int) -> None:
        for n in a.under(node, whole["footprint"]):
            add(level, _path(a, n["id"]), n)
            if n["id"] != assortment.UNPLACED:
                walk(n["id"], level + 1)

    add(0, "Whole portfolio", whole)
    walk(None, 1)
    return out


def _about(a: assortment.Assortment, exported_at: str) -> list[list]:
    s = assortment.summed(a.lines)
    out = [["Confidential", "This file holds sales figures."], ["Portfolio", a.name],
           ["Indicator", " › ".join(json.loads(a.method)) if a.method else ""], ["Exported at", exported_at],
           ["Products in the sum", f"{s['counted']} of {s['products']}"],
           ["Products no longer in their list, left out", a.delisted],
           ["Sums", "A node holds everything below it: do not add its sub-nodes to it again."],
           ["Left out", "Nothing is extrapolated; the note of a product says why it is not in the sum."]]
    for d in a.deliveries:
        for item, words in (("units", "Units sold"), ("revenue", "Revenue")):
            if d[item]:
                out.append([f"{words}, {d['label']}", f"{d[item]['file']}, column {d[item]['column']}, imported {d[item]['at'][:10]}"])
    return out


def export_file(portfolio_id: str, fmt: str, method: str | None = None) -> dict:
    """The file to hand to the person: ``{filename, base64, mime, rows}``."""
    with store.reading() as conn:
        a = assortment.read(conn, portfolio_id, method)
    rows, exported_at = product_rows(a), now_iso()
    stem = "".join(c if c.isalnum() or c in "-_ " else "_" for c in a.name).strip()[:80] or "portfolio"
    if fmt == "csv":
        data, mime = export_engine.rows_to_csv(PRODUCT_COLUMNS, rows).encode("utf-8"), "text/csv"
    else:
        check_sheet(PRODUCT_COLUMNS, len(rows), "product")
        wb, buf = Workbook(write_only=True), io.BytesIO()
        for title, table in (("Products", [PRODUCT_COLUMNS, *rows]), ("Sums", [NODE_COLUMNS, *node_rows(a)]),
                             ("About", _about(a, exported_at))):
            ws = wb.create_sheet(title)
            for row in table:
                append_row(ws, row)
        wb.save(buf)
        data, mime = buf.getvalue(), XLSX_MIME
    return {"filename": f"{stem} assortment footprint {exported_at[:10]}.{fmt}", "mime": mime, "rows": len(rows),
            "base64": base64.b64encode(data).decode("ascii")}
