/**
 * AI model catalog — the shape every row follows, how its columns were filled, and how the app looks a
 * row up and orders the list. The rows themselves live in openrouterModels.ts (the models reached
 * through OpenRouter) and directModels.ts (the ones reached at a vendor directly, with their hand-kept
 * prices); what follows applies to both.
 *
 * Temperatures were researched per concrete model version (July 2026, new rows October and December 2026), per the
 * vendors' own docs/model cards. The modern pattern: reasoning-tuned models are calibrated to their DEFAULT
 * sampling values, and the frontier vendors removed the knob entirely — `null` means "do not send
 * the parameter at all":
 *   - Claude Sonnet 5.5 / Opus 5.5 / Fable 5.2 / Haiku 5.5: Anthropic REMOVED temperature/top_p/top_k from the
 *     API (non-default values → HTTP 400, since Opus 4.7) → null (omit).
 *   - Gemini 3.8 Flash: Google explicitly recommends REMOVING sampling params on Gemini 3.x —
 *     reasoning is optimised for the defaults → null (omit).
 *   - Gemini 4 Neon / Carbon / Hydrogen: Google's Gemini 4 migration notes say to remove temperature, top_p
 *     and top_k (in-range values are ignored, out-of-range ones are a 400) → null (omit).
 *   - DeepSeek V4.1 Flash 1017: the model card recommends 1.0 (top_p 1.0); the V4 docs warn that LOWERING
 *     temperature collapses the reasoning chain, and DeepSeek's own API ignores it while thinking → 1.0.
 *   - Kimi K3.1 Pro: Moonshot states no recommendation — the card's 1.0 / top_p 0.95 is the setting its
 *     benchmarks ran at, and Kimi K3 before it had sampling fixed server-side → null (omit).
 *   - MiniMax M3.1 Flash: model card recommends 1.0 (top_p 0.95) → 1.0.
 *   - GLM 5.3 / 5.4: Z.AI recommends 1 (top_p 0.95); never tune temperature and top_p together → 1.0.
 *   - Qwen3.8 2.4T A95B: model card recommends 1.0 (top_p 0.95, top_k 20) → 1.0.
 *   - Amazon Ergo: model card recommends 1.0 (top_p 0.99) → 1.0.
 *   - Step 5: StepFun states no value for it and its client guides leave temperature at the default; the
 *     1.0 (top_p 0.95) on Step 5 Preview's card is the Preview's → null (omit).
 *   - GPT-6.3 Astra / 6.2 Sol / 6.1 Terra / Luna, MiMo-V2.6-Pro, GLM 5.3 Flash, Hy4: reasoning models
 *     without a stated vendor value → null (omit).
 *
 * Pricing ($/1M tokens) of the OpenRouter rows is NOT hard-coded — it is fetched live from OpenRouter
 * (see openrouterListings.ts) and merged with these ratings for the settings info table. The direct
 * rows carry hand-kept list prices instead (directModels.ts).
 *
 * RATINGS: every `intelligence` value was pulled from the Artificial Analysis Data API on
 * **2026-12-13**, in one pass. The whole column moves together or not at all: scores compare only
 * within one index version, and a single row patched from a newer index makes a column that is only
 * ever read as a ranking quietly meaningless.
 *
 *   - `intelligence` = AA Intelligence Index **v5**, field `artificial_analysis_intelligence_index`,
 *     from `GET /api/v2/language/models/free`. The free API now returns it as the whole number the public
 *     chart shows; until the November pull it came to one decimal. Rows whose figures differ by one point
 *     may therefore be closer or further apart than they look.
 *
 * There is no agentic column any more. AA's Agentic Index came with v4.3; under v5 the API returns
 * it for no model at all, and a second column that is empty in every row says nothing.
 *
 * Do not re-read the scores off the website by hand: `backend/local/aa_ratings/` (local, gitignored)
 * pulls them, joins them to these ids by slug, and prints the drift. Adding a model means adding it
 * to that folder's `model_map.json` too, and then the next pull covers it like the rest.
 *
 * Index versions move numbers without any model changing: v4.1.1 → v4.3 cost every model roughly
 * 14 points, and v4.3 → v5 reshuffled the field instead (Astra +4, Opus 5.5 +1.5, GLM 5.3 −13,
 * MiMo-V2.6-Pro −16). A v4.3 figure of ~53 for Fable 5.1 was once rejected as "implausible, below
 * Sonnet 5's 55" when 55 was a v4.1.1 number. It was right. A figure that looks wrong against this
 * column is first of all a figure from a different index.
 *
 * Where a model is rated per reasoning effort, the HIGHEST variant is taken, consistently — on AA
 * that is the bare slug (`gpt-6-sol` = "GPT-6 Sol (Max)"; the lower efforts carry their own
 * `-high`/`-medium`/… slugs). It is the only choice that compares like with like, but note that
 * without a choice under Settings → AI → Models PrismLCA sends no `reasoning_effort` (a chat model
 * with a `minChatEffort` gets that floor instead), so what you get is the provider default, which for
 * several models is far below the max row (GPT-6 Luna: 28 at max, 18 at medium, 9
 * non-reasoning). `reasoningEfforts` per row lists what the setting may
 * offer — the levels the model's API documents (OpenRouter's reasoning-tokens guide and
 * the vendors' pages); a row without it offers only the default, because an unsupported level is a
 * 400 that costs a run. The loop falls back to the default once if the API rejects a level.
 * Gemini 3.8 Flash is AA's "(high)" row — its top effort there, and also its best score; Gemini 4
 * Carbon's "(High)" row is its top effort too, and Neon's and Hydrogen's top is "(Xhigh)".
 *
 * `null` means AA does not rate it, not that it scored zero, and the table renders it as "–". The
 * speech model carries it for good (AA rates it on its speech leaderboard instead). One chat row
 * carries it as well — Qwen3.8 2.4T A95B: AA lists it but has not run it on v5. The next pull fills
 * it; until then it sorts last in its lab. (Kimi K2.6 was removed from the catalogue rather than kept
 * as a row with nothing to say — an unrated row is worth keeping only where the model itself is still
 * worth offering. The unrated DeepSeek V4.1 Flash and Kimi K3 rows gave way to their rated successors.)
 *
 * Artificial Analysis requires attribution wherever these numbers are shown. The Settings table
 * carries it under the column; `docs/DATENHERKUNFT.md` carries the source row.
 */
import {
  DEFAULT_MODEL_ID,
  defaultChatModelFor,
  type AiProviderId,
  type ReasoningEffort
} from '../../shared/aiDefaults'
import { labKey } from '../../shared/labKey'
import { DIRECT_MODELS } from './directModels'
import { OPENROUTER_MODELS } from './openrouterModels'
import { loadUserModelsFromUserData } from './userModels'

export interface AiModel {
  id: string // the provider's model id (OpenRouter: 'vendor/model'; direct: bare, e.g. 'gpt-6.2-sol')
  /** Which API serves this model. Absent = 'openrouter', so the original catalogue reads unchanged. */
  provider?: AiProviderId
  /**
   * Hand-maintained LIST prices in $/1M tokens — REQUIRED on every direct-vendor entry (OpenAI,
   * Google; models.test.ts enforces it) and absent on OpenRouter entries, whose prices are fetched
   * live. Neither direct vendor reports a cost, so this table is what the cost breaker, the ledger and
   * the per-message cost are computed from. The rows and the rules for keeping them live in
   * directModels.ts.
   */
  pricing?: { input: number; cachedInput: number; output: number }
  /** A price change the vendor has already announced, from the given day (YYYY-MM-DD) on. Read through
   *  `priceOn` (directModels.ts), never directly — the transports and the table must agree on the day. */
  priceChanges?: Array<{ from: string; input: number; cachedInput: number; output: number }>
  /** Prices for a request whose prompt is LONGER than `above` tokens, cache reads and writes counted in —
   *  the whole request is then billed at these (Claude Haiku 5.5: five times the short-prompt price above
   *  100,000 tokens). Read by the transport per request; the table shows the short-prompt price. */
  longPrompt?: { above: number; input: number; cachedInput: number; output: number }
  /** The day (YYYY-MM-DD) from which the vendor bills writing a prompt into its cache WITHOUT reporting how
   *  many tokens it wrote — Google's Gemini 4 rows from 2027-01-12. The transport then books the writes by
   *  rule (directModels.ts, GOOGLE_CACHE_WRITE_FACTOR); read through `unreportedWriteFactor`. Vendors that
   *  report their writes (Anthropic, OpenAI) are priced from the report and need no day here. */
  cacheWritesFrom?: string
  label: string // human name
  /** Short quality/cost hint, shown in the pickers. Strength first, price second, "open weight"
   *  where the weights are published. Every one was re-checked against the v5 ratings below and the
   *  OpenRouter prices of 2026-12-13 (the cheapest endpoint the provider allowlist and the zero-retention
   *  default leave), and a superlative is re-checked whenever either moves. "Top tier" is the five rows
   *  from 59 up, "strong" the four from 50 to 57. Rankings among the open and cheap rows say
   *  "highest-rated"/"lowest-rated": Qwen3.8 2.4T is unrated under v5, so Kimi K3.1 Pro (47) holds its
   *  end only among the rated ones until the next pull. On a direct vendor's list a superlative is
   *  about that list, the only one the table shows. A price word is a class, not a number: "cheapest"
   *  ≈ $0.10/$0.50, "very cheap" under $0.50 in, "cheap" under $1 in, "low-mid" ≈ $1–1.50 in,
   *  "mid" ≈ $2/$10, "upper-mid" ≈ $3–4 in, "premium" ≈ $8/$40, "priciest" the top row of a list;
   *  "lowest price here" is the one row below all of them. "slow" goes last, and only on a row whose
   *  runs we timed ourselves at more than three times a default chat model's: no measurement, no
   *  "slow". The measurements and the rule are in measuredPace.ts; models.test.ts holds every row to
   *  them. */
  descriptor: string
  temperature: number | null // researched per-model value; null = omit the parameter (vendor default)
  intelligence: number | null // Artificial Analysis Intelligence Index
  vision: boolean // accepts image input (gates the canvas-screenshot tool)
  /** false = shown in the cost/info table but NOT offered as a chat model (e.g. the STT model). */
  selectable?: boolean
  /**
   * true = the provider only caches the prompt prefix when we mark it explicitly with a
   * `cache_control` breakpoint (Anthropic). Everyone else either caches automatically (OpenAI,
   * DeepSeek, Google) or not at all, and would reject/ignore the marker — so we only send it here.
   * The breakpoint sits on the system prompt, which caches everything before it: the tool
   * definitions (all of them — see `docs/ai-tool-manifest.json` for the current count) plus the
   * system prompt itself, i.e. the whole constant block that we would otherwise pay for on every
   * single turn. A figure was written out here once and was wrong within a fortnight; what matters
   * is that it is the whole block, not how many it happens to be today.
   */
  explicitCache?: boolean
  /**
   * true = this row came from the user's own `models.json`, not from the catalogue below. Shown as
   * such (a mark in the table, a suffix in the pickers) and never rated: see `userModels.ts`.
   */
  userAdded?: true
  /**
   * Whether this model is offered the `plan` tool — the checklist it keeps beside the chat.
   * Hand-set per row, never derived from the ratings columns (those move with every index version). `false`
   * removes the tool AND its prompt paragraph
   * for the run, and `execute.ts` refuses the name if the model guesses it anyway; a plan an earlier
   * model left behind stays readable but frozen. Absent = true (user-added rows and the default).
   *
   * The split follows the vendors' own judgement about their top models, not a measurement of ours:
   * Anthropic turned its task tools off for newer Claude models ("Claude keeps track of multi-step
   * work without a written checklist, and the tools' definitions and reminders take up context"), and
   * Codex made `update_plan` opt-in for everyone (CLI 0.152.0, 31.08.2026). MEASURED: GLM 5.3 Flash finished
   * the same task in fewer rounds and at lower cost with the list in both measured pairs (38 vs 57, 50 vs 62
   * rounds), while Sonnet 5.5 finished in 24 rounds without it and never lost the thread. The other rows of each
   * class are set by class, not by their own run — whoever measures one, records it there. A model that
   * lets the list stand still while it works is reminded every 25 calls (planReminder.ts).
   */
  planTool?: boolean
  /**
   * Usable context in tokens, used to size history compaction. Only set where the figure is known
   * with confidence — an unset value falls back to a deliberately conservative default, because
   * guessing too HIGH re-introduces the mid-task context overflow this is meant to prevent.
   */
  contextTokens?: number
  /**
   * The most output tokens (thinking included) one request may ask this model for, where the vendor's
   * limit is below what its transport asks by default — the run then asks for this instead of being
   * bounced. Absent = the transport's own ceiling applies. Read by the Google transport.
   */
  maxOutputTokens?: number
  /**
   * The reasoning-effort levels this model's API accepts (shared/aiDefaults.ts), in ascending order;
   * what the "Reasoning effort" setting offers beside "Default". Absent = the setting offers only the
   * default. Hand-set per row from the vendors' docs, see the ratings block above for the sources.
   */
  reasoningEfforts?: ReasoningEffort[]
  /**
   * The level the API uses when no effort is sent, where the vendor documents it — the pickers then read
   * "Default (medium)" instead of a bare "Default". Absent = undocumented, and the picker says no more.
   */
  defaultEffort?: ReasoningEffort
  /**
   * The lowest effort this model may run at AS THE CHAT MODEL: the pickers offer nothing below it and no
   * "Default", and the chat run lifts a lower or absent choice to it (shared/aiDefaults.ts `chatEffort`).
   * For models that measurably drop whole parts of a study below that level. The other roles — research,
   * review, writer, import matching — are not affected. `minChatEffortNote` is the line shown at the
   * picker to say why.
   */
  minChatEffort?: ReasoningEffort
  minChatEffortNote?: string
  /** The effort a research leg runs at on this row (subagent.ts); absent = `low`. Set only where a measurement
   *  showed the legs search too shallowly at low — the row says what was measured. */
  researchEffort?: ReasoningEffort
  /** false = the provider will not run its web search for this model, so it cannot do research: the research
   *  picker leaves it out, and a research leg asked to run on it runs on the provider's research default
   *  (subagent.ts). Absent = it can. Set where the provider refuses it, the row says how that was found. */
  webSearch?: false
}

/**
 * The catalogue as it is maintained: the OpenRouter rows (openrouterModels.ts), then the rows served by
 * a vendor directly, with their hand-kept prices (directModels.ts). Nothing displays this order:
 * {@link getModels} returns the sorted view, and that is the only one exported.
 */
const CATALOGUE: AiModel[] = [...OPENROUTER_MODELS, ...DIRECT_MODELS]

/**
 * Display order for the pickers AND the settings table: **lab A→Z, then the strongest model of
 * that lab first.** Derived rather than hand-kept, so a new entry sorts itself in.
 *
 * Why not the order the rows are written in: that was the order models happened to be ADDED, which
 * put GLM 5.3 five rows away from GLM 5.3 Flash and scattered every family.
 *
 * Why not plain alphabetical by label: it groups by accident of naming — Claude would sit at F, O
 * and S, and GLM would land beside GPT.
 *
 * Why not by `intelligence` alone, tempting as it is for a comparison table: that column moves
 * with every index version. v4.1.1 → v4.3 shifted every figure by roughly 14 points, which would
 * have reshuffled the whole list; nothing would sit twice where the reader left it. Grouping by
 * lab is stable, it makes the logo column read as blocks instead of confetti, and inside a family
 * "which Claude, which GPT" is exactly the question the strength answers.
 *
 * Unrated rows (`null`) go last within their own lab — Whisper closes the OpenAI block rather than
 * leaving it. `label` breaks any remaining tie so the order is deterministic across runs.
 */
function byLabThenStrength(a: AiModel, b: AiModel): number {
  const lab = labKey(a.id).localeCompare(labKey(b.id))
  if (lab !== 0) return lab
  const ai = a.intelligence ?? -Infinity
  const bi = b.intelligence ?? -Infinity
  if (ai !== bi) return bi - ai
  return a.label.localeCompare(b.label)
}

const BUILTIN_IDS = new Set(CATALOGUE.map((m) => m.id))
const SORTED_BUILTINS = [...CATALOGUE].sort(byLabThenStrength).map((m) => Object.freeze(m))

let _userModels: AiModel[] = []
let _userProblems: string[] = []
let _models: readonly AiModel[] = Object.freeze([...SORTED_BUILTINS])

/**
 * What PrismLCA refused in `models.json`, one line each — surfaced under the settings table.
 */
export function getUserModelProblems(): string[] {
  return _userProblems
}

/**
 * The catalogue this process runs on: the built-in list in display order, then the user's own
 * models. Every entry is frozen, and a change REPLACES the array rather than mutating it — a run
 * resolves its model once (agent.ts) and keeps that object for the whole turn, so an entry that
 * could change underneath it would rewrite a configuration already in flight.
 *
 * Adding or removing through Settings takes effect at once; that is safe because it only ever adds
 * or drops WHOLE entries. Nothing an in-flight run already holds is touched, and a dropped id
 * degrades the same way a stored id from the other provider always has.
 */
export function getModels(): readonly AiModel[] {
  return _models
}

/** Replace the user half of the catalogue. Called at startup and after an edit in Settings. */
export function setUserModels(load: { models: AiModel[]; problems: string[] }): void {
  _userModels = load.models
  _userProblems = load.problems
  _models = Object.freeze([...SORTED_BUILTINS, ..._userModels])
}

/** The user's own rows, for writing the file back. */
export function getUserModels(): AiModel[] {
  return _userModels
}

export { BUILTIN_IDS }

setUserModels(loadUserModelsFromUserData(BUILTIN_IDS))

/**
 * The catalogue this process runs on: the built-in list in display order, then the user's own
 * models. ONE immutable generation per process — the entries are frozen because `runAgent`
 * captures its model before the first await and reuses it across rounds, so an object that could
 * change afterwards would silently rewrite a configuration already in flight.
 */

// Re-exported so existing importers of models.ts keep working; the value itself is shared with
// the renderer (see src/shared/aiDefaults.ts).
export { DEFAULT_MODEL_ID }

type ProviderKey = AiProviderId

const providerOf = (m: AiModel): ProviderKey => m.provider ?? 'openrouter'

const defaultIdFor = (p: ProviderKey): string => defaultChatModelFor(p)

/** Does the catalogue offer this id under this provider? Used to sanitize STORED model choices when
 *  the active provider changes: a Sonnet-5 id under the OpenAI provider is not an error, it is a
 *  choice that is inactive there — it degrades to '' (= the role's default) instead of a 404. */
export function modelBelongsTo(id: string | undefined, p: ProviderKey): boolean {
  return !!id && getModels().some((m) => m.id === id && providerOf(m) === p)
}

/** A catalogue id that belongs to a DIRECT provider and not to OpenRouter — a choice made under
 *  another provider, which must not travel to OpenRouter as-is. */
export function isDirectOnlyId(id: string): boolean {
  const direct: ProviderKey[] = ['anthropic', 'google', 'mistral', 'openai']
  return direct.some((p) => modelBelongsTo(id, p)) && !modelBelongsTo(id, 'openrouter')
}

/** The catalogue entry for this id UNDER THIS PROVIDER — an unknown id, or one belonging to the
 *  other provider, falls back to that provider's default rather than travelling to the wrong API. */
export function findModel(id: string | undefined, provider: ProviderKey = 'openrouter'): AiModel {
  return (
    getModels().find((m) => m.id === id && providerOf(m) === provider) ??
    getModels().find((m) => m.id === defaultIdFor(provider))!
  )
}
