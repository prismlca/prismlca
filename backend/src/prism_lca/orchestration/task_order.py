"""Which queued product of a run a free worker takes next: the workers spread over the families.

Products of one family run into the same questions. Built side by side, each settles them on its own; built one
after another, the next finds the answers of the one before in the knowledge base (a claim tells the others that a
question is being researched, but nobody waits for it, claims.py). So a worker takes, in this order:

1. a product of the family with the fewest products in work;
2. of those, one that was begun before (a check failed, a decision was answered, the run was resumed), so that no
   half-built model is left lying while its family starts another;
3. of the family with the most products queued: left for last, a large family would keep all workers side by side;
4. the first in the run's order.

The order never holds a product back: with fewer families than workers, a family has several in work. A product
without a family shares no questions and counts for itself. The pilot wave has its own rules for who may start and
for the order of the pilots (pilots.py); its followers follow this order.
"""
from __future__ import annotations

from prism_lca.orchestration import runs  # as a module: it imports this one

#: The family a task counts under: the one its run was planned with, or its product's for a task that has none (one
#: that changes or recomputes a model), or the task itself. Over ``task t`` and ``product p``.
FAMILY = "COALESCE(NULLIF(t.family_key, ''), NULLIF(p.family_key, ''), t.id)"

#: The order above, over the rows of :func:`queued`.
SPREAD = "t.family_busy, t.attempts = 0, t.family_queued DESC, t.sort"


def queued() -> str:
    """SQL for the queued tasks of the run ``?``, as ``t``, each with how many of its family are in work and how
    many are queued; conditions on ``t`` and an order follow. The families are counted once for the whole run, not
    once per task."""
    active = ", ".join(f"'{s}'" for s in runs.ACTIVE)
    return (
        "SELECT t.id, t.lease FROM ("
        "SELECT t.*, SUM(t.state != 'queued') OVER family AS family_busy, "
        "SUM(t.state = 'queued') OVER family AS family_queued "
        "FROM task t LEFT JOIN product p ON p.id = t.product_id "
        f"WHERE t.run_id = ? AND t.state IN ('queued', {active}) WINDOW family AS (PARTITION BY {FAMILY})"
        ") t WHERE t.state = 'queued'"
    )
