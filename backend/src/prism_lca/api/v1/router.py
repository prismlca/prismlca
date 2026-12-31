"""Aggregates all v1 routers under a single include point."""
from __future__ import annotations

from fastapi import APIRouter

from prism_lca.api.v1 import (
    ai,
    bundle,
    calc,
    databases,
    dataimport,
    distances,
    export,
    files,
    interop,
    lcia,
    model,
    model_restore,
    params,
    projects,
    provenance,
    report,
    report_ai,
    report_external,
    report_outline,
    report_palettes,
    report_reading,
    report_review,
    reservation,
    scenarios,
    search,
    sensitivity,
    setup,
    study,
    system,
    views,
)
from prism_lca.orchestration import assortment_routes as orchestration_assortment
from prism_lca.orchestration import doubt_routes as orchestration_doubts
from prism_lca.orchestration import knowledge_routes as orchestration_knowledge
from prism_lca.orchestration import photo_routes as orchestration_photos
from prism_lca.orchestration import precheck_routes as orchestration_precheck
from prism_lca.orchestration import reference_routes as orchestration_references
from prism_lca.orchestration import review_routes as orchestration_review
from prism_lca.orchestration import router as orchestration
from prism_lca.orchestration import run_routes as orchestration_runs
from prism_lca.orchestration import version_routes as orchestration_versions
from prism_lca.orchestration import work_order_routes as orchestration_work_orders

api_router = APIRouter()
api_router.include_router(system.router)
api_router.include_router(projects.router)
api_router.include_router(databases.router)
api_router.include_router(model.router)
api_router.include_router(model_restore.router)
api_router.include_router(params.router)
api_router.include_router(scenarios.router)
api_router.include_router(study.router)
api_router.include_router(provenance.router)
api_router.include_router(calc.router)
api_router.include_router(sensitivity.router)
api_router.include_router(lcia.router)
api_router.include_router(report.router)
# Same prefix, second half of the same surface: the chapters a model writes and the checks around
# them. Included after `report` so a shared path prefix keeps the order the two files read in.
api_router.include_router(report_ai.router)
# The second reader's brief for a written chapter (the reader itself runs in the main process).
api_router.include_router(report_review.router)
# The colour sets, built-in and the user's own: the same `/report` prefix, no database in their paths.
api_router.include_router(report_palettes.router)
# What an external agent reads of a report (the `report_read` tool): list, chapters in full, search.
api_router.include_router(report_reading.router)
# …and the two routes through which it changes a chapter's text (the `report_edit` tool).
api_router.include_router(report_external.router)
api_router.include_router(report_outline.router)
api_router.include_router(export.router)
api_router.include_router(interop.router)
api_router.include_router(search.router)
api_router.include_router(setup.router)
api_router.include_router(ai.router)
api_router.include_router(files.router)
api_router.include_router(views.router)
api_router.include_router(bundle.router)
api_router.include_router(dataimport.router)
api_router.include_router(distances.router)
# The workspace reservation a batch run takes before it builds models (engine/reservation.py).
api_router.include_router(reservation.router)
# The orchestration mode's own routes (portfolios, product lists). The one place outside the package that
# imports it; the app's switch decides whether anyone calls them.
api_router.include_router(orchestration.router)
# …and its runs that build models (tasks, attempts, bindings), under the same prefix.
# …and what keeps a batch consistent: knowledge, claims, the pilot release, precedents.
api_router.include_router(orchestration_runs.router)
api_router.include_router(orchestration_work_orders.router)
api_router.include_router(orchestration_precheck.router)
api_router.include_router(orchestration_knowledge.router)
# …and the review of what was built: priorities, the queue, accepting, answers, results.
api_router.include_router(orchestration_review.router)
api_router.include_router(orchestration_doubts.router)
api_router.include_router(orchestration_photos.router)
api_router.include_router(orchestration_references.router)
api_router.include_router(orchestration_assortment.router)
api_router.include_router(orchestration_versions.router)
