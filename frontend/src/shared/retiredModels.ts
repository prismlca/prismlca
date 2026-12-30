/**
 * Catalogue rows that gave way to a successor: which id a stored choice of a retired model stands for today.
 *
 * A stored model id outlives the catalogue. Without the move, a role set to a retired row falls back to
 * the role's default on the next run — someone who had chosen GPT-6 Astra as the reviewer would review
 * with the default chat model from then on, and nothing would say so. A successor is the same model line
 * in its newer revision, or, where a line ends, the row that took its place at the same price, so the
 * choice moves rather than being cleared.
 *
 * Shared, because main runs the successor and the window has to show the same one: settings.json is migrated
 * once (main/ai/retiredModels.ts), an orchestration profile keeps the id it was saved with.
 *
 * A successor is always a row of today's catalogue: when it retires in turn, every entry that named it
 * moves on to its own successor in the same commit, so a choice never lands on a retired row in one step
 * and needs no second lookup (the tests hold the table to that).
 */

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
  },
  11: {
    // The 5.6 revisions, each at its predecessor's price. For Opus the move changes the terms too: Anthropic
    // keeps requests to 5.6 for 30 days and no endpoint is zero-retention, which 5.5 had — the What's-new
    // entry and PRIVACY.md say so.
    'anthropic/claude-sonnet-5.5': 'anthropic/claude-sonnet-5.6',
    'claude-sonnet-5-5': 'claude-sonnet-5-6',
    'anthropic/claude-opus-5.5': 'anthropic/claude-opus-5.6',
    'claude-opus-5-5': 'claude-opus-5-6'
  }
}

/** Every retired id, whichever schema moved it — for a choice stored outside settings.json. */
export const RETIRED_MODELS: Readonly<Record<string, string>> = Object.assign(
  {},
  ...Object.values(RETIRED_BY_SCHEMA)
)

/** The id a stored choice stands for today: its successor when it names a retired row, else itself. A
 *  model someone added back under "Add model" with the old id is a row again, and stays what they chose. */
export function successorOf(
  id: string,
  models: ReadonlyArray<{ id: string }>,
  retired: Readonly<Record<string, string>> = RETIRED_MODELS
): string {
  const next = retired[id]
  return next && !models.some((m) => m.id === id) ? next : id
}
