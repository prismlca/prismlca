/**
 * Catalogue rows that gave way to a successor, and the move of a stored choice from the one to the
 * other (settings.ts runs it once, as a schema migration).
 *
 * A stored model id outlives the catalogue. Without the move, a role set to a retired row falls back to
 * the role's default on the next run — someone who had chosen GPT-6 Astra as the reviewer would review
 * with the default chat model from then on, and nothing would say so. A successor is the same model line
 * in its newer revision, or, where a line ends, the row that took its place at the same price, so the
 * choice moves rather than being cleared.
 *
 * A successor is always a row of today's catalogue: when it retires in turn, every entry that named it
 * moves on to its own successor in the same commit, so a choice never lands on a retired row in one step
 * and needs no second lookup (the tests hold the table to that).
 */
import type { ReasoningEffort } from '../../shared/aiDefaults'

/** Retired catalogue id → the row that replaced it, grouped by the settings schema whose migration moves
 *  the choices stored in settings.json (settings.ts): a file passes each group once, as it passes that
 *  schema. Both routes of a model are listed, since a stored id belongs to one provider. */
export const RETIRED_BY_SCHEMA: Readonly<Record<number, Readonly<Record<string, string>>>> = {
  8: {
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
  },
  9: {
    // Gemini 3.8 Flash costs what the Gemini 4 workhorse costs from 2027-01-01, at a far lower rating. It
    // moved to Gemini 4 Hydrogen first, and now to Hydrogen's successor (group 10).
    'google/gemini-3.8-flash': 'google/gemini-helium',
    'gemini-3.8-flash': 'gemini-helium'
  },
  10: {
    // Gemini 4 Hydrogen gives way to Gemini Helium, Google's successor to it at the same price.
    'google/gemini-4-hydrogen': 'google/gemini-helium',
    'gemini-4-hydrogen': 'gemini-helium'
  }
}

/** Every retired id, whichever schema moved it — for a choice stored outside settings.json. */
export const RETIRED_MODELS: Readonly<Record<string, string>> = Object.assign(
  {},
  ...Object.values(RETIRED_BY_SCHEMA)
)

interface Row {
  id: string
  reasoningEfforts?: readonly ReasoningEffort[]
}

/** The id a stored choice stands for today: its successor when it names a retired row, else itself. A
 *  model someone added back under "Add model" with the old id is a row again, and stays what they chose. */
export function successorOf(
  id: string,
  models: readonly Row[],
  retired: Readonly<Record<string, string>> = RETIRED_MODELS
): string {
  const next = retired[id]
  return next && !models.some((m) => m.id === id) ? next : id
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
