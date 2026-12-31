"""Routes of the delivered values that look wrong (product_doubts.py): the list to correct at its source, a person's
judgement of one, and the file for whoever keeps the product data."""
from __future__ import annotations

import base64
import io
from typing import Literal

from fastapi import APIRouter
from openpyxl import Workbook
from pydantic import BaseModel, Field

from prism_lca.engine import export as export_engine
from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import product_doubts, store
from prism_lca.orchestration.deps import DEPENDENCIES
from prism_lca.orchestration.portfolios import check_portfolio
from prism_lca.orchestration.results_export import XLSX_MIME, append_row

router = APIRouter(prefix="/orchestration", tags=["orchestration"], dependencies=DEPENDENCIES)
PERSON = "you"

COLUMNS = ["product_key", "product_name", "column", "delivered", "read_as", "right_value", "status", "reason",
           "reported_at", "judged_at"]


class JudgeBody(BaseModel):
    verdict: product_doubts.Verdict
    #: With "wrong": the right value as the person knows it, for whoever corrects the list.
    right_value: str = Field(default="", max_length=product_doubts.MAX_LIKELY)


class DoubtVerdict(JudgeBody):
    id: str = Field(min_length=1, max_length=40)


@router.get("/portfolios/{portfolio_id}/doubts", summary="Delivered values that look wrong, to be corrected at their source")
def list_doubts(portfolio_id: str) -> dict:
    return {"doubts": _read(portfolio_id)[1]}


@router.put("/portfolios/{portfolio_id}/doubts/{doubt_id}", summary="Judge a delivered value: wrong, or right as delivered")
def judge_doubt(portfolio_id: str, doubt_id: str, body: JudgeBody) -> dict:
    """The product data stay as delivered."""
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        product_doubts.judge(conn, portfolio_id, doubt_id, body.verdict, body.right_value, PERSON)
    return {"judged": True}


# A GET: it writes nothing, so it works while a run holds the workspace.
@router.get("/portfolios/{portfolio_id}/doubts/export", summary="The values to correct as XLSX or CSV (base64)")
def export_doubts(portfolio_id: str, format: Literal["xlsx", "csv"] = "xlsx") -> dict:  # noqa: A002 - query name
    """The confirmed ones and those nobody judged yet, which the status column tells apart; what was judged right as
    delivered needs no correction."""
    name, doubts = _read(portfolio_id)
    rows = [[d["key"], d["name"] or "", d["column"], d["cell"], d["delivered"], d["right_value"] or
             (d["likely"] if d["state"] == product_doubts.SUSPECTED else ""),
             "confirmed wrong" if d["state"] == product_doubts.WRONG else "not judged yet", d["reason"], d["created_at"],
             d["judged_at"] or ""] for d in doubts if d["state"] != product_doubts.RIGHT]
    stem = "".join(c if c.isalnum() or c in "-_ " else "_" for c in name).strip()[:80] or "portfolio"
    if format == "csv":
        data, mime = export_engine.rows_to_csv(COLUMNS, rows).encode("utf-8"), "text/csv"
    else:
        wb, buf = Workbook(write_only=True), io.BytesIO()
        ws = wb.create_sheet("To correct")
        for row in (COLUMNS, *rows):
            append_row(ws, row)
        wb.save(buf)
        data, mime = buf.getvalue(), XLSX_MIME
    return {"filename": f"{stem} product data to correct {now_iso()[:10]}.{format}", "mime": mime, "rows": len(rows),
            "base64": base64.b64encode(data).decode("ascii")}


def _read(portfolio_id: str) -> tuple[str, list[dict]]:
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found", status_code=404)
        name = check_portfolio(conn, portfolio_id)["name"]
        return name, product_doubts.listing(conn, portfolio_id)
