"""The orchestration mode's own data: portfolios, the product lists they come from, their tree, the
processing profile and the fixed rules.

Everything here is a layer *over* PrismLCA. It reads the workspace (backgrounds, skills) and keeps its
own state in one SQLite file under ``prism_meta/orchestration/``; it never writes a model. Nothing outside
this package imports it except the router list (``api/v1/router.py``) — ``tests/test_orchestration_fence.py``
holds that line, so the whole package can be switched off, emptied or taken out without a model noticing.
"""
