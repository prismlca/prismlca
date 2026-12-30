/**
 * The move of the choices stored in settings.json from a retired catalogue row to its successor (settings.ts
 * runs it once per schema, as a migration). Which row stands for which is shared/retiredModels.ts.
 */
import type { ReasoningEffort } from '../../shared/aiDefaults'
import { successorOf } from '../../shared/retiredModels'

interface Row {
  id: string
  reasoningEfforts?: readonly ReasoningEffort[]
}

/**
 * Moves every role set to an id of `retired` (one group of RETIRED_BY_SCHEMA) onto its successor, and
 * copies the per-model settings stored under the old id (`reasoningEffort`, `planToolByModel`) to the new
 * one where the new one has none of its own — an effort level only where the successor's row offers it.
 * The old entries stay: they cost nothing, and they apply again should someone add the retired model back
 * under "Add model". Pure: returns a changed copy, or null when nothing in `data` named a retired row.
 */
export function moveRetiredChoices(
  data: Record<string, unknown>,
  roleKeys: readonly string[],
  models: readonly Row[],
  retired: Readonly<Record<string, string>>
): Record<string, unknown> | null {
  const out: Record<string, unknown> = { ...data }
  let changed = false
  for (const key of roleKeys) {
    const id = out[key]
    if (typeof id === 'string' && successorOf(id, models, retired) !== id) {
      out[key] = successorOf(id, models, retired)
      changed = true
    }
  }
  const byModel = (key: string, keep: (successor: string, value: unknown) => boolean): void => {
    const stored = out[key]
    if (!stored || typeof stored !== 'object' || Array.isArray(stored)) return
    const map: Record<string, unknown> = { ...(stored as Record<string, unknown>) }
    let copied = false
    for (const [old, successor] of Object.entries(retired)) {
      if (!(old in map) || successor in map || !keep(successor, map[old])) continue
      map[successor] = map[old]
      copied = true
    }
    if (copied) {
      out[key] = map
      changed = true
    }
  }
  byModel('reasoningEffort', (successor, value) =>
    (models.find((m) => m.id === successor)?.reasoningEfforts ?? []).includes(value as ReasoningEffort)
  )
  byModel('planToolByModel', (_successor, value) => typeof value === 'boolean')
  return changed ? out : null
}
