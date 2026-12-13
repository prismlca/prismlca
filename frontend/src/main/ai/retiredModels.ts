/**
 * Catalogue rows that gave way to a successor, and the move of a stored choice from the one to the
 * other (settings.ts runs it once, as a schema migration).
 *
 * A stored model id outlives the catalogue. Without the move, a role set to a retired row falls back to
 * the role's default on the next run — someone who had chosen GPT-6 Astra as the reviewer would review
 * with the default chat model from then on, and nothing would say so. Each successor below is the same
 * model line in its newer revision, at the same price or lower, so the choice moves rather than being
 * cleared.
 */
import type { ReasoningEffort } from '../../shared/aiDefaults'

/** Retired catalogue id → the row that replaced it. Both routes of a model are listed, since a stored id
 *  belongs to one provider. */
export const RETIRED_MODELS: Readonly<Record<string, string>> = {
  // Replaced on 2026-12-13 by the newest revision of each line.
  'openai/gpt-6-astra': 'openai/gpt-6.3-astra',
  'gpt-6-astra': 'gpt-6.3-astra',
  'openai/gpt-6.1-sol': 'openai/gpt-6.2-sol',
  'gpt-6.1-sol': 'gpt-6.2-sol',
  'moonshotai/kimi-k3': 'moonshotai/kimi-k3.1-pro',
  'deepseek/deepseek-v4.1-flash': 'deepseek/deepseek-v4.1-flash-1017',
  // Google has deprecated Argon and routes its requests to Carbon, at Carbon's price, from 2026-12-15.
  'google/gemini-4-argon': 'google/gemini-4-carbon',
  'gemini-4-argon': 'gemini-4-carbon'
}

interface Row {
  id: string
  reasoningEfforts?: readonly ReasoningEffort[]
}

/** The id a stored choice stands for today: its successor when it names a retired row, else itself. A
 *  model someone added back under "Add model" with the old id is a row again, and stays what they chose. */
export function successorOf(id: string, models: readonly Row[]): string {
  const next = RETIRED_MODELS[id]
  return next && !models.some((m) => m.id === id) ? next : id
}

/**
 * Moves every role set to a retired id onto its successor, and copies the per-model settings stored
 * under the old id (`reasoningEffort`, `planToolByModel`) to the new one where the new one has none of
 * its own — an effort level only where the successor's row offers it. The old entries stay: they cost
 * nothing, and they apply again should someone add the retired model back under "Add model". Pure:
 * returns a changed copy, or null when nothing in `data` named a retired row.
 */
export function moveRetiredChoices(
  data: Record<string, unknown>,
  roleKeys: readonly string[],
  models: readonly Row[]
): Record<string, unknown> | null {
  const out: Record<string, unknown> = { ...data }
  let changed = false
  for (const key of roleKeys) {
    const id = out[key]
    if (typeof id === 'string' && successorOf(id, models) !== id) {
      out[key] = successorOf(id, models)
      changed = true
    }
  }
  const byModel = (key: string, keep: (successor: string, value: unknown) => boolean): void => {
    const stored = out[key]
    if (!stored || typeof stored !== 'object' || Array.isArray(stored)) return
    const map: Record<string, unknown> = { ...(stored as Record<string, unknown>) }
    let copied = false
    for (const [old, successor] of Object.entries(RETIRED_MODELS)) {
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
