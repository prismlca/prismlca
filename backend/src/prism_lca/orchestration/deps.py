"""What every ``/api/v1/orchestration`` route depends on: the token, and while a batch run holds the workspace,
that only the run changes the orchestration data — a profile, a rule, a product or the data folder changed
under it would change what it builds against (engine/reservation.py)."""
from __future__ import annotations

from fastapi import Depends, Request

from prism_lca.api.v1.deps import require_token
from prism_lca.engine import reservation


def _unchanged_while_a_run_works(request: Request) -> None:
    # The sweep after a restart runs before any run can hold the workspace again; what a pre-check's request cost is
    # booked whoever holds it, for the money is spent.
    if request.method not in ("GET", "HEAD") and not request.url.path.endswith(("/runs/sweep", "/precheck/book")):
        reservation.assert_may_write("changing the orchestration data")


DEPENDENCIES = [Depends(require_token), Depends(_unchanged_while_a_run_works)]
