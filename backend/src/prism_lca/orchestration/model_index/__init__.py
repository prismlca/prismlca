"""The model index and its filter language: what every foreground model of the workspace contains, keyed by the
model alone, and the expressions that select models by it.

This package is the product-independent half of the orchestration mode's selection: it knows models, their
processes, inputs, tags and results, and nothing about products, portfolios, bindings or runs. The orchestration
registers its own fields (``product.*``, ``family``, ``status`` …) on top through a context of its own
(orchestration/filter_fields.py). A fence test keeps the line: nothing in here imports the rest of the
orchestration package except its store, and no product table is named — so the index can move into the core
later by moving this folder.
"""
