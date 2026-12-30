/**
 * AI defaults shared by the main process and the renderer.
 *
 * These were duplicated in three places each (models.ts / CanvasChat.tsx / Settings.tsx for the
 * model, agent.ts / CanvasChat.tsx / Settings.tsx for the round budget), so changing one silently
 * left the Settings dialog and the actual behaviour disagreeing.
 *
 * Constraints for anything added here: plain values only — no imports, no Node APIs, no DOM APIs.
 * This is the one module compiled into BOTH bundles (electron-vite builds main, preload and renderer
 * separately), and it is listed in both tsconfigs; a dependency that exists on only one side would
 * break the other's build rather than fail loudly here.
 */

/** Model a fresh install chats with on OpenRouter — the same one as under the direct-OpenAI provider
 *  (it used to be GLM 5.3 Flash). Measured first, on the plan-eval task
 *  (PET bottle, cradle-to-gate) against earlier runs: GPT-6.1 Sol finished in 37 rounds
 *  with no rejected call and no error, 0.098 kg CO₂e, $0.64 and 6:40 min — GLM 5.3 Flash 57 rounds,
 *  3 failed calls, 19 min, $0.28; Sonnet 5.5 24 rounds, $1.59. Twice the cheap default's cost
 *  bought a third fewer rounds, a clean run and a third of the time; the cost limit per run stays
 *  the guard. Its successor 6.2 Sol took over without a run of its own: the same tier and price, two
 *  points higher on AA's v5 index, and 6.1 Sol left the catalogue. OpenAI models are exempt from the
 *  zero-retention request by default (DEFAULT_ZDR_EXCEPT_OPENAI), so this default sends chats to OpenAI
 *  under its own retention terms — PRIVACY.md says so. Existing installs keep the model stored on their
 *  first start. */
export const DEFAULT_MODEL_ID = 'openai/gpt-6.2-sol'

/** Chat default under the direct-OpenAI provider — the balanced tier of the current family: 6.2 Sol,
 *  between 6.3 Astra above and 6.1 Terra and 6 Luna below, the model OpenAI's docs name "to balance
 *  intelligence and cost". Ids verified against developers.openai.com on 2026-12-13. */
export const DEFAULT_OPENAI_MODEL_ID = 'gpt-6.2-sol'

/** Chat default under the direct-Google provider: Gemini Helium, the Gemini 4 workhorse Google's docs
 *  name for new projects, and the only chat model in the catalogue a free-tier key reaches — a first try
 *  with a fresh AI Studio key must not end in a quota error before the first answer, which rules out Neon
 *  and Carbon. It replaced Gemini 4 Hydrogen, its predecessor at the same price: 55 against 50 on the AA
 *  index. Unmeasured in our runs under Google. Id verified against Google's model docs and model list on
 *  2026-12-21. */
export const DEFAULT_GOOGLE_MODEL_ID = 'gemini-helium'

/** Chat default under the direct-Anthropic provider: Claude Sonnet 5.6, Anthropic's middle tier — the
 *  same class as the OpenAI default (6.2 Sol) at the same list price. It took over from Sonnet 5.5 at that
 *  model's price and rates seven points higher; unmeasured in our runs. Opus 5.6 rates higher still, at twice
 *  the price, and Anthropic keeps its requests for 30 days, which is no default to choose for someone; it
 *  and Fable 5.2 stay one click away in the picker. Id verified against Anthropic's model docs on
 *  2026-12-30. */
export const DEFAULT_ANTHROPIC_MODEL_ID = 'claude-sonnet-5-6'

/** Chat default under the direct-Mistral provider: Z.ai's GLM 5.4, which Mistral hosts on its own servers.
 *  The highest-rated model on Mistral's list (37 against Mistral Large 4's 24 in the 2026-12-21 pull; GLM
 *  5.3, ten points below it on the previous index, is unrated on this one), at GLM 5.3's list price,
 *  generally available there, so it falls under zero retention where an account has it, and it takes images,
 *  which GLM 5.3 on Mistral does not (no canvas screenshots, no attached pictures). Mistral's web search
 *  refuses it, which costs the chat nothing: under Mistral the chat never searches itself, and its research
 *  legs run on the research role's model (Large 4, main/ai/roleDefaults.ts). Unmeasured in our runs, as GLM
 *  5.3 was before it. GLM 5.3, Large 4 and the rest stay one click away in the picker. Id verified against
 *  Mistral's model docs on 2026-12-13. */
export const DEFAULT_MISTRAL_MODEL_ID = 'zai-glm-5-4'

/** The AI providers PrismLCA talks to: OpenRouter, and four vendors directly. One union for main and
 *  renderer, so a new provider is a compile error at every place that has to decide about it. */
export type AiProviderId = 'openrouter' | 'anthropic' | 'google' | 'mistral' | 'openai'

/** The chat default per provider — the one place the constants above are told apart. */
export function defaultChatModelFor(p: AiProviderId): string {
  if (p === 'anthropic') return DEFAULT_ANTHROPIC_MODEL_ID
  if (p === 'openai') return DEFAULT_OPENAI_MODEL_ID
  if (p === 'google') return DEFAULT_GOOGLE_MODEL_ID
  if (p === 'mistral') return DEFAULT_MISTRAL_MODEL_ID
  return DEFAULT_MODEL_ID
}

/**
 * The review default per provider — the model that argues against the study (review_model) and reads
 * every drafted report chapter. The strong model of each list rather than its cheapest: in a series of
 * practice runs the review was the only check that found errors in the substance of a model. Not
 * measured as reviewers. Under Anthropic, Mistral and OpenAI it is the chat default itself, so an untouched
 * setup reviews its own work; the review answer then calls it a self-review, and Settings says so.
 */
export function defaultReviewModelFor(p: AiProviderId): string {
  if (p === 'anthropic') return 'claude-sonnet-5-6'
  if (p === 'openai') return 'gpt-6.2-sol'
  if (p === 'google') return 'gemini-4-neon'
  if (p === 'mistral') return 'zai-glm-5-4'
  return 'z-ai/glm-5.3'
}

/** A stored or IPC-supplied provider value, sanitised: anything unknown is OpenRouter. */
export function asAiProvider(value: unknown): AiProviderId {
  return value === 'anthropic' || value === 'openai' || value === 'google' || value === 'mistral'
    ? value
    : 'openrouter'
}

/**
 * Default tool-round budget per turn (a round may fire several tool calls). Deliberately high: the
 * assistant is meant to carry out larger multi-step tasks. Overridable in Settings → AI.
 *
 * Raised from 40 after a cradle-to-grave model with all transports needed roughly 500 tool calls and
 * hit the ceiling three times — each stop leaving a half-applied model behind, which is worse than a
 * long run. The batch arguments on the edit tools cut the call count sharply, so this is headroom
 * rather than an invitation to spend it.
 */
/**
 * The day the hand-maintained OpenAI list prices were last checked against OpenAI's pricing docs.
 *
 * Here rather than in `main/ai/directModels.ts`, where the prices themselves live, for the one reason that
 * matters: the settings table PRINTS it, and the renderer cannot import from main. A date the reader
 * can see is also the pressure that keeps it honest — "checked when the catalogue changes" is a
 * promise, "as of 30 August 2026" is a fact the reader can weigh.
 *
 * **Bump this in the same commit as any OpenAI price.** `models.test.ts` cannot tell a stale date
 * from a fresh one, so nothing but the habit protects it.
 */
export const OPENAI_PRICES_CHECKED = '2026-12-13'

/** The same date for the hand-maintained Google list prices (ai.google.dev/gemini-api/docs/pricing), under
 *  the same rule: bump it in the same commit as any Google price, including a scheduled change. */
export const GOOGLE_PRICES_CHECKED = '2026-12-21'

/** The same date for the hand-maintained Anthropic list prices (platform.claude.com/docs/en/about-claude/pricing),
 *  under the same rule: bump it in the same commit as any Anthropic price. */
export const ANTHROPIC_PRICES_CHECKED = '2026-12-30'

/** The same date for the hand-maintained Mistral list prices (docs.mistral.ai/inference/pricing, standard
 *  tier) and its EU surcharge, under the same rule: bump it in the same commit as any Mistral price. */
export const MISTRAL_PRICES_CHECKED = '2026-12-03'

/**
 * The Artificial Analysis pull behind the `intelligence` column: the day it was fetched,
 * and the Intelligence Index version those scores belong to.
 *
 * Here for the same reason as the date above — the settings table prints both, and the renderer
 * cannot import from main. The version is not decoration: AA scores compare within one version
 * only, so "43.8" without "v4.3" beside it is a number the reader cannot place, and v4.1.1 → v4.3
 * moved every model in the catalogue by double digits without any model changing.
 *
 * **Bump both in the same commit as the column in `main/ai/openrouterModels.ts` and `directModels.ts`**, and move the whole column
 * at once — `backend/local/aa_ratings/` (local, gitignored) pulls it and prints the drift.
 */
export const AA_RATINGS_PULLED = '2026-12-30'
export const AA_INDEX_VERSION = '5.1'

export const DEFAULT_MAX_ROUNDS = 150

/**
 * Default spend ceiling per run in USD; 0 disables the circuit breaker.
 *
 * Raised from 2. Two is where the brake stops being a backstop and becomes the
 * thing that ends normal work: on the models actually used for a study, the ledger puts a call at
 * 0.07-0.12 $, so two dollars is under thirty calls — well inside a single chapter run, and each
 * stop leaves a half-written document behind. The same argument that took `DEFAULT_MAX_ROUNDS` from
 * 40 to 150.
 *
 * Fifteen rather than the ceiling: the brake only settles up BETWEEN rounds, so it cannot end a
 * single runaway reply (that is what `DEFAULT_MAX_TOKENS` is for) — which means the number is what a
 * mistake costs before anything notices. For the default chat model the figure is academic either
 * way: GLM 5.3 Flash measured 0.006 $/call, so 150 rounds cannot reach even the old two dollars. It
 * bites only once someone moves to a frontier model, and that is exactly the user it should let
 * finish.
 */
export const DEFAULT_MAX_COST_USD = 15

/**
 * Preferred minimum provider throughput in tokens/second, as OpenRouter's `preferred_min_throughput`.
 *
 * Routing picks an endpoint per request, and the spread is not academic: the same model on the same
 * prompt was measured at ~4.5 tokens/s once and, two minutes later, at ~20 — the first run
 * spent nineteen minutes reasoning and returned nothing. Nothing in the request expressed a
 * preference either way.
 *
 * This is deliberately a PREFERENCE, not a filter. OpenRouter documents it as never able to prevent
 * a request from running: endpoints that meet the threshold are favoured, and if none does, the
 * request goes out exactly as it does today. That asymmetry decides the default. Setting it too high
 * costs nothing — the preference simply matches nothing and routing behaves as before; setting it
 * too low leaves the degraded endpoints eligible. So 20 rather than 15: the good run measured ~20
 * tokens/s END TO END, and a provider's own p50 is the generation rate without the thinking pauses
 * and first-token wait folded in, so its real figure sits comfortably above that. 15 would still
 * admit an endpoint only three times better than the one that wasted twenty minutes.
 *
 * A bare number applies to the p50 (median) of the provider's last five minutes. 0 switches it off.
 */
export const DEFAULT_MIN_THROUGHPUT = 20
export const MAX_MIN_THROUGHPUT = 500

/**
 * Web lookups the provider may run INSIDE one reply (OpenRouter's `openrouter:web_search` /
 * `openrouter:web_fetch` server tools and Anthropic's `web_search` / `web_fetch`, `max_uses` on each).
 *
 * Why a cap at all: a server tool is not a cheap side call. OpenRouter runs the model again with the
 * whole conversation after every lookup, and the round's usage sums those passes — in one
 * measured run a single round reported 375k prompt tokens for an 85k conversation (three passes,
 * 0.24 $ instead of 0.06 $). The most any chat round was seen to use is two lookups; twelve per tool
 * leaves room for a real search-and-open sequence, also for a model that searches and reads a lot,
 * without letting one answer run to thirty passes (OpenRouter's own default). 0 = send no cap and take
 * the provider's default (Anthropic has none).
 *
 * OpenRouter and OpenAI count the cap per request. Anthropic counts it across the tool loop — every
 * request whose last message holds only tool results continues the turn — so there the cap holds for the
 * whole answer to a message until the app adds a note of its own.
 *
 * OpenRouter holds the cap, but its usage report does not show it: `web_search_requests` counts the
 * searches the model asked for, including the ones refused once the cap was reached. Over 214 research
 * requests at a cap of eight the report said up to fourteen, while the searches and pages OpenRouter
 * billed (its generation record) never went past eight; some models keep asking after the refusal.
 */
export const DEFAULT_WEB_LOOKUPS_PER_ANSWER = 12
export const MAX_WEB_LOOKUPS_PER_ANSWER = 30

/** Whole number 0…MAX; anything unreadable reads as the default (0 means "no cap"). */
export function clampWebLookups(value: unknown, fallback = DEFAULT_WEB_LOOKUPS_PER_ANSWER): number {
  const n = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(n)) return fallback
  return Math.min(MAX_WEB_LOOKUPS_PER_ANSWER, Math.max(0, Math.round(n)))
}

/**
 * The same cap for one request of a research agent (`research_bom`, `research_web`), a setting of its
 * own because research is where the lookups happen: a research request exists to search and read,
 * and it went out without any cap — up to the provider's thirty searches and thirty pages, each
 * re-reading everything gathered so far. Measured over nine modelling runs: 7 to 13 research requests
 * carried 4.2 to 5.0 million input tokens per run on one model (350,000 to 700,000 per request),
 * three times what the whole chat cost.
 *
 * On one measured bill-of-materials order of six components per variant, the model that reads most took
 * 2.6 million input tokens and $0.80 without a cap, 1.2 million and $0.67 with eight, 0.65 million and
 * $0.41 with four; a model that searches little by itself was hardly touched by eight. Four was cheaper
 * again, but with a cap one or two of the six components needed a second request where none did without,
 * and one run at four lost the heaviest part — too few runs to call four safe.
 *
 * Twelve, the chat's value: at eight, the models that search and read most ended nearly every research
 * request at the cap (one of them 77 of 79, on both tools), while the default research model reached it
 * in 5 of 104. Twelve gives the thorough ones room and leaves the frugal one where it was; the runaway to
 * thirty stays cut. For a cheap model the search fee is most of what a request costs (about nine tenths
 * of it on the default research model), so the cap bounds the fee as much as the passes. 0 = send no cap
 * and take the provider's default.
 */
export const DEFAULT_RESEARCH_WEB_LOOKUPS = 12

export function clampResearchWebLookups(value: unknown): number {
  return clampWebLookups(value, DEFAULT_RESEARCH_WEB_LOOKUPS)
}

/** Clamp the throughput preference; 0 (or anything unreadable) means "express no preference". */
export function clampMinThroughput(value: unknown): number {
  const n = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(n) || n <= 0) return 0
  return Math.min(MAX_MIN_THROUGHPUT, Math.round(n))
}

/**
 * How many questions one `research_web` call may fan out in parallel.
 *
 * Letting the tool take a list of questions cut a research phase from minutes-in-sequence down to
 * the length of its slowest leg — but every leg is a separate sub-agent with its own paid web
 * search, and each may retry once, so the bill scales with the WIDTH of the fan rather than with the
 * number of calls. Measured on one run: two `research_web` calls became eight
 * sub-agent calls and 930k prompt tokens, and research went from 18 % of a run's cost to 50 %.
 *
 * Six, raised from four after a picture-frame run asked five questions in one call: the
 * fifth was reported back as `not_researched` (correctly — the ceiling is never silent) and then cost
 * a second `research_web` call of 50.8 s minutes later for that one question. The legs run in
 * parallel, so a wider fan is wall-clock free; what it costs is one paid web search per leg, which is
 * why there is a ceiling at all. Six fits "these five facts are still missing" with room to spare and
 * keeps the worst case near a dozen sub-calls. Raise it in Settings → AI when a study needs a wider
 * sweep and the cost ceiling has the headroom; questions beyond the limit are still not dropped
 * silently, the tool says which ones it did not run.
 */
export const DEFAULT_MAX_RESEARCH_QUESTIONS = 6
export const MIN_RESEARCH_QUESTIONS = 1
export const MAX_RESEARCH_QUESTIONS = 10

/** Clamp the parallel-research width into the supported window. */
export function clampResearchQuestions(value: unknown): number {
  const n = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(n)) return DEFAULT_MAX_RESEARCH_QUESTIONS
  return Math.min(MAX_RESEARCH_QUESTIONS, Math.max(MIN_RESEARCH_QUESTIONS, Math.round(n)))
}

/**
 * Ceiling on the tokens one model reply may produce (`max_tokens`).
 *
 * Sending nothing at all leaves the length entirely to the provider default, which is how a model
 * that fell into a repetition loop ("Let me go." several hundred times) could keep generating: the
 * per-turn cost breaker only settles up between rounds, so it cannot end a single runaway reply. The
 * stream-side repetition detector is the sharp instrument; this is the backstop.
 *
 * The bounds are not decoration. Below the minimum, legitimate long answers get truncated — the
 * closing summaries of a real model build measured ~7k tokens, and a report chapter can exceed that;
 * above the maximum, a runaway reply gets expensive before anything notices.
 *
 * 75 000 rather than the earlier 50 000: reasoning tokens count against this ceiling, and a model that
 * thinks at length can spend all of it before writing a word. Measured: a reviewer reasoned through
 * 50 000 tokens (~200k characters), stopped on `length` with an empty answer and needed a second
 * attempt — a quarter of an hour for one review. The default also reaches the helpers that pass no
 * limit of their own (review, research, import matching).
 */
export const DEFAULT_MAX_TOKENS = 75_000
export const MIN_MAX_TOKENS = 20_000
export const MAX_MAX_TOKENS = 250_000

/**
 * The same ceiling for the report writer, which gets its own: a chapter is the
 * longest single answer the app asks for, and it is written by reasoning models.
 *
 * Derived from the runs on record, since no ledger keeps single replies: one report run wrote
 * nine chapters in 115 184 output tokens (≈ 13 000 each, ~100 tokens/s), Qwen 3.8 Max averaged
 * 7 200 per call over 576 writer calls and spent up to 250 s on one chapter (≈ 25 000 tokens at that
 * rate), GLM 5.3 Flash averaged 9 900. Above the chat ceiling and four times the largest chapter
 * seen — room for a long annex on a model that thinks at length, while a runaway still stops. A
 * reply that does hit it is continued, not cut (reportWriter, MAX_CONTINUATIONS).
 */
export const DEFAULT_WRITER_MAX_TOKENS = 100_000

/** Clamp a user-entered value into the supported window; non-numbers fall back to `fallback`. */
export function clampMaxTokens(value: unknown, fallback: number = DEFAULT_MAX_TOKENS): number {
  const n = typeof value === 'number' ? value : Number(value)
  if (!Number.isFinite(n)) return fallback
  return Math.min(MAX_MAX_TOKENS, Math.max(MIN_MAX_TOKENS, Math.round(n)))
}

/**
 * Route chat/agent traffic only to OpenRouter providers that keep no data (`data_collection: deny`).
 * On by default — LCA models carry client data. Switching it off widens the provider pool (some
 * models are served ONLY by logging providers and fail with "no endpoints" while this is on).
 *
 * Applies to chat, sub-agents and the report writer. Voice transcription and embeddings enforce
 * zero data retention unconditionally and ignore this setting.
 */
export const DEFAULT_ZERO_DATA_RETENTION = true

/**
 * Exceptions to the switch above, per vendor — the same shape OpenRouter's own privacy settings
 * use, and for the same reason they document: "you may want to enforce ZDR for all other models
 * while keeping first-party Anthropic, OpenAI and Google endpoints available".
 *
 * ON by default, because OFF is not free: measured against `/api/v1/endpoints/zdr` on 2026-09-10
 * for Fable 5.1, on 2026-11-12 for its successor and on 2026-12-30 for Opus 5.6, `anthropic/claude-fable-5.2`
 * and `anthropic/claude-opus-5.6` have **no** zero-retention endpoint at all ("Covered Models", kept 30 days on
 * every surface), so strict ZDR would take the two strongest models in the catalogue out of use on first launch. The Anthropic and OpenAI
 * models PrismLCA offers are first-party or Azure/Bedrock/Vertex — vendors with contractual retention
 * terms, not the long tail these settings exist to guard against.
 *
 * OpenRouter's per-request `zdr` is a single boolean: the per-model-group fields
 * (`enforce_zdr_anthropic` …) exist only account-wide and on guardrails. So the exception is made
 * HERE, by omitting the flag for those vendors — same effect, and it stays visible in PrismLCA.
 * Note the request flag ORs with the account setting: if ZDR is enforced on the OpenRouter account,
 * no exception here can loosen it.
 */
export const DEFAULT_ZDR_EXCEPT_ANTHROPIC = true
export const DEFAULT_ZDR_EXCEPT_OPENAI = true
/**
 * Google (Gemini) joined the two above for the same measured reason taken one step
 * further: Google now logs prompts for abuse monitoring on the Gemini API (ai.google.dev/gemini-api/docs/zdr,
 * updated 2026-09-14: "for guaranteed zero data retention … use Vertex AI"), and Vertex warns that
 * "zero data retention may not be possible" for its Advanced AI models (Advanced AI Safety Addendum).
 * OpenRouter announced it in a banner on its site: from 2026-10-18 every Google model requires "Safety
 * Retention", so its Google endpoints leave the ZDR list. Strict ZDR would
 * then answer 404 for every Gemini row. Vertex and AI Studio are Google's own first-party endpoints,
 * paid, with contractual terms and no training on paid traffic — the class this exception is for.
 * The rule is by MODEL vendor (`google/…`), so it also covers Gemma rows a user adds, whoever serves them.
 */
export const DEFAULT_ZDR_EXCEPT_GOOGLE = true

/**
 * The reasoning-effort levels a request may ask for, in ascending order — OpenRouter's unified
 * `reasoning.effort` and OpenAI's Responses `reasoning.effort` share this vocabulary, `max` included
 * (checked 2026-11-12). Which of them a MODEL accepts is per catalogue row (`reasoningEfforts` in
 * main/ai/models.ts): Anthropic answers 400 to `none`, GPT-6.3 Astra and 6.2 Sol have no `none`, GLM maps
 * anything above `high` to its own `max`, and so on.
 * The setting stores one choice per model id; absent or '' = send nothing, the API's own default —
 * which for several models is well below the top row the catalogue's ratings were measured at.
 */
export const REASONING_EFFORTS = ['none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max'] as const
export type ReasoningEffort = (typeof REASONING_EFFORTS)[number]

export const REASONING_EFFORT_LABELS: Record<ReasoningEffort, string> = {
  none: 'None — answer without thinking',
  minimal: 'Minimal',
  low: 'Low',
  medium: 'Medium',
  high: 'High',
  xhigh: 'Extra high',
  max: 'Max — the most the model will think'
}

/** The same levels as one word each — the tick labels of the effort scale, where up to seven of them
 *  share one row. */
export const REASONING_EFFORT_SHORT: Record<ReasoningEffort, string> = {
  none: 'None',
  minimal: 'Minimal',
  low: 'Low',
  medium: 'Medium',
  high: 'High',
  xhigh: 'X-high',
  max: 'Max'
}

const effortRank = (e: ReasoningEffort): number => REASONING_EFFORTS.indexOf(e)

/** What the chat-effort rule reads of a catalogue row — main's `AiModel` and the renderer's copy both fit. */
export interface EffortRow {
  reasoningEfforts?: readonly ReasoningEffort[]
  minChatEffort?: ReasoningEffort
}

/**
 * The levels a model offers in the CHAT role: its documented levels from its `minChatEffort` up, or all
 * of them without a floor. The floor is the chat's alone — the other roles never send the stored choice.
 */
export function chatEffortLevels(row: EffortRow | undefined): ReasoningEffort[] {
  const all = [...(row?.reasoningEfforts ?? [])]
  const floor = row?.minChatEffort
  return floor ? all.filter((l) => effortRank(l) >= effortRank(floor)) : all
}

/**
 * The level a chat run sends for a model: the stored choice, or the model's floor when the choice is
 * below it or is Default (absent / ''); '' = send nothing. A stored level the row does not offer — one a
 * catalogue update took away, such as 6.1 Sol's old `minimal` — counts as Default, so the picker never
 * shows Default while main sends the old level. One rule for main (which sends it) and the pickers
 * (which show it), so the two cannot disagree.
 */
export function chatEffort(
  stored: ReasoningEffort | '' | undefined,
  row: EffortRow | undefined
): ReasoningEffort | '' {
  const offered = stored && row?.reasoningEfforts?.includes(stored) ? stored : ''
  const floor = row?.minChatEffort
  if (!floor) return offered
  return offered && effortRank(offered) >= effortRank(floor) ? offered : floor
}

/**
 * The user's per-model choice about the `plan` tool (Settings → AI → Models): `true` offers it to a model
 * whose catalogue row has it off, `false` takes it from one that has it on. Only the deviations are
 * stored — an id that is absent follows the catalogue. A stored value crosses IPC and may come from a
 * hand-edited file, so only booleans under a non-empty id survive.
 */
export function sanitisePlanToolOverrides(value: unknown): Record<string, boolean> {
  const out: Record<string, boolean> = {}
  if (!value || typeof value !== 'object' || Array.isArray(value)) return out
  for (const [id, v] of Object.entries(value as Record<string, unknown>))
    if (id && typeof v === 'boolean') out[id] = v
  return out
}

/** Whether a model gets the plan tool — one rule for the run (main) and the plan card (renderer): the
 *  user's override if there is one, else the catalogue row, where an absent `planTool` means on. */
export function planToolOn(
  id: string,
  catalogueDefault: boolean | undefined,
  overrides: Record<string, boolean> | undefined
): boolean {
  const chosen = overrides?.[id]
  return typeof chosen === 'boolean' ? chosen : catalogueDefault !== false
}

/** The name of a scale step: a level's short name, or "Default" — with the level the API then uses in
 *  brackets where the vendor documents it ("Default (medium)"). */
export function effortStepName(step: ReasoningEffort | '', apiDefault?: ReasoningEffort): string {
  if (step) return REASONING_EFFORT_SHORT[step]
  return apiDefault ? `Default (${REASONING_EFFORT_SHORT[apiDefault].toLowerCase()})` : 'Default'
}

/** The stored per-model choices, cleaned: only known levels, keyed by a non-empty model id. */
export function sanitiseReasoningEfforts(value: unknown): Record<string, ReasoningEffort> {
  const out: Record<string, ReasoningEffort> = {}
  if (!value || typeof value !== 'object' || Array.isArray(value)) return out
  for (const [id, v] of Object.entries(value as Record<string, unknown>)) {
    if (id && typeof v === 'string' && (REASONING_EFFORTS as readonly string[]).includes(v))
      out[id] = v as ReasoningEffort
  }
  return out
}
