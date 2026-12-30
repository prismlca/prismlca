/**
 * The models PrismLCA reaches at the vendor directly — Anthropic, Google, Mistral and OpenAI — with the
 * list prices we keep by hand for them.
 *
 * None of these vendors reports a cost per request or publishes prices over an API, so every row here
 * MUST carry `pricing` (models.test.ts enforces it), and the cost breaker, the ledger and the per-message
 * cost are computed from it by the transports (providers/anthropic.ts, google.ts, mistral.ts, openai.ts). A stale
 * price is a silently mis-calibrated cost limit, which is why the prices sit together on one page with
 * the date they were checked (`OPENAI_PRICES_CHECKED` / `GOOGLE_PRICES_CHECKED` in shared/aiDefaults.ts,
 * printed by the settings table) and why a price change the vendor has ANNOUNCED is entered as a dated
 * `priceChanges` step rather than remembered: a cost limit that silently counts half from the day the new
 * price applies is worse than none.
 *
 * The OpenRouter half of the catalogue is openrouterModels.ts; its prices arrive live.
 */
import type { AiModel } from './models'

/** The list price that applies on `day` (YYYY-MM-DD, default today): the latest `priceChanges` step
 *  that has begun, else `pricing`. Undefined for a row without hand-kept prices (OpenRouter's). */
export function priceOn(
  m: Pick<AiModel, 'pricing' | 'priceChanges'>,
  day: string = new Date().toISOString().slice(0, 10)
): AiModel['pricing'] {
  let price = m.pricing
  for (const step of m.priceChanges ?? []) {
    if (step.from <= day) price = { input: step.input, cachedInput: step.cachedInput, output: step.output }
  }
  return price
}

/** The price of one request whose prompt is `promptTokens` long — cache reads and writes counted in:
 *  the row's long-prompt prices above its threshold (they apply to the WHOLE request), else the day's
 *  list price. One rule for every transport that synthesizes a cost. */
export function priceFor(
  m: Pick<AiModel, 'pricing' | 'priceChanges' | 'longPrompt'>,
  promptTokens: number,
  day?: string
): AiModel['pricing'] {
  return m.longPrompt && promptTokens > m.longPrompt.above ? m.longPrompt : priceOn(m, day)
}

/**
 * Hand-maintained NON-TOKEN list prices (developers.openai.com pricing docs; the date of the last
 * check is `OPENAI_PRICES_CHECKED` in shared/aiDefaults.ts, which the settings table prints —
 * bump it here and there in the same commit),
 * kept beside the per-model `pricing` table so every hand-kept number lives on one page: OpenAI
 * publishes no pricing API, so whoever touches an OpenAI entry re-verifies these two as well.
 */
//: The web_search tool bills per CALL on top of the tokens: $10 per 1k calls.
export const OPENAI_WEB_SEARCH_USD_PER_CALL = 0.01
//: Per-minute list price of the transcription model (see OPENAI_STT_MODEL in providers/openai.ts).
export const OPENAI_STT_USD_PER_MINUTE = 0.0045
/** Writing a prompt prefix into OpenAI's cache costs this multiple of the input price instead of the input
 *  price (GPT-5.6 and later, which every OpenAI row is): the 30-minute lifetime, the default and the only
 *  one PrismLCA asks for. The usage reports the written tokens (`cache_write_tokens`); a later read costs
 *  the row's `cachedInput`. */
export const OPENAI_CACHE_WRITE_FACTOR = 1.25
/** The same for a 12-hour cache entry, which only a request setting PrismLCA does not send would create;
 *  the usage reports those tokens apart (`ttl_12h_tokens`), so they are priced as what they are. */
export const OPENAI_CACHE_WRITE_12H_FACTOR = 2.5
/** The shortest prompt GPT-5.6 and later cache at all (visible input tokens, the docs' "minimum cacheable
 *  prompt length"): a shorter one is neither read from nor written to the cache. */
export const OPENAI_CACHE_MIN_PROMPT = 1024

/**
 * Google's search grounding bills per QUERY the model runs, not per request: "a customer-submitted
 * request to Gemini may result in one or more queries to Google Search, and you will be charged for
 * each individual search query" — $14 per 1,000 for Gemini 3 and newer (aistudio.google.com/docs/pricing,
 * checked with GOOGLE_PRICES_CHECKED). The first 5,000 queries a month are free on a paid key; the
 * synthesis does not know where the month stands and books every query, so a figure is an upper bound.
 */
export const GOOGLE_SEARCH_USD_PER_QUERY = 0.014

/**
 * From a row's `cacheWritesFrom` on (2027-01-12 for every Gemini 4 model), Google bills the tokens it writes
 * into its implicit cache at this multiple of the input price instead of the input price (ai.google.dev/
 * gemini-api/docs/caching, "Upcoming Gemini 4 caching and pricing changes", checked with
 * GOOGLE_PRICES_CHECKED). Caching stays on by default: without a request change, eligible context is written
 * for five minutes, and a later read costs the row's `cachedInput`.
 *
 * The usage says how many tokens were read from the cache (`total_cached_tokens`) but not how many were
 * written, so providers/google.ts books every uncached token of a prompt at or above GOOGLE_CACHE_MIN_PROMPT
 * as written. Each request of a conversation is the previous one plus what came since, so that is what a
 * write covers; where Google writes less, the figure is high by a quarter of the input price of each token
 * it did not write — the side a cost limit can bear. Should the usage start to report the written tokens,
 * the transport reads them instead, as providers/openai.ts does.
 */
export const GOOGLE_CACHE_WRITE_FACTOR = 1.25
/** The shortest prompt Gemini 4 caches at all (the docs' "minimum input tokens"): a shorter one is neither
 *  read from nor written to the cache. */
export const GOOGLE_CACHE_MIN_PROMPT = 4096

/**
 * The multiple of the input price at which a prompt token that was NOT read from the cache is booked when no
 * count of written tokens stands behind the figure: Google's usage on a Gemini 4 row (it never says what was
 * written), and a request that ended without any usage report (providers/unreportedUsage.ts). Where the vendor
 * writes such a token into its cache and bills that on `day` (YYYY-MM-DD, default today; the same day rule as
 * `priceOn`) — every OpenAI row, a row's `cacheWritesFrom` once begun — it counts as written, provided the
 * prompt of `promptTokens` reaches the vendor's caching floor; otherwise, and on every other row, 1. A usage
 * that does count its writes (OpenAI's, Anthropic's) is priced from that count instead.
 */
export function unreportedWriteFactor(
  m: Pick<AiModel, 'provider' | 'cacheWritesFrom'>,
  promptTokens: number,
  day: string = new Date().toISOString().slice(0, 10)
): number {
  if (m.provider === 'openai') return promptTokens >= OPENAI_CACHE_MIN_PROMPT ? OPENAI_CACHE_WRITE_FACTOR : 1
  if (m.cacheWritesFrom != null && m.cacheWritesFrom <= day)
    return promptTokens >= GOOGLE_CACHE_MIN_PROMPT ? GOOGLE_CACHE_WRITE_FACTOR : 1
  return 1
}

/**
 * Anthropic's non-token list prices (platform.claude.com/docs/en/about-claude/pricing, checked with
 * ANTHROPIC_PRICES_CHECKED). The web_search server tool bills per search on top of the tokens — $10 per
 * 1,000, a failed search not at all — and its results then count as input tokens like any other text.
 */
export const ANTHROPIC_WEB_SEARCH_USD_PER_SEARCH = 0.01
/** Writing a prompt prefix into Anthropic's cache costs this multiple of the input price (the
 *  five-minute cache, the only one PrismLCA asks for); a later read costs the row's `cachedInput`. */
export const ANTHROPIC_CACHE_WRITE_FACTOR = 1.25

/**
 * Mistral's built-in web search bills per call on top of the tokens — $30 per 1,000 (mistral.ai/pricing,
 * API tab, checked with MISTRAL_PRICES_CHECKED) — and what it reads comes back as `connector_tokens`,
 * which the transport books as input.
 */
export const MISTRAL_WEB_SEARCH_USD_PER_CALL = 0.03

/**
 * Mistral's EU endpoint, where every request but a web search goes (providers/mistralWire.ts), bills tokens at
 * 1.1 × the list prices of the catalogue rows (docs.mistral.ai/inference/regional-inference, checked with
 * MISTRAL_PRICES_CHECKED). The rows keep the published list prices, so they can be checked against Mistral's
 * page; the transport applies the factor.
 */
export const MISTRAL_EU_PRICE_FACTOR = 1.1

/** Shown at the chat-model pickers beside GPT-6 Luna's effort floor (`minChatEffort`), on both its
 *  rows — here rather than in models.ts because that file imports this one, not the other way round. */
export const LUNA_CHAT_EFFORT_NOTE =
  'Luna models reliably only at high effort or above — at lower settings it can miss whole parts of a model.'

export const DIRECT_MODELS: AiModel[] = [
  // --- Direct-Anthropic catalogue (Settings → AI → provider 'Anthropic') --------------------------
  //
  // Verified on 2026-11-08 (Fable 5.2 on 2026-11-12) against Anthropic's Models API (ids, 1M context,
  // 128K output, effort low–max, web search, image and PDF input on all four) and its pricing page; on
  // 2026-12-13 against its models overview and pricing page again: still the four newest generally
  // available models (Claude Mythos 5.2 is Fable 5.2 for verified organisations only), at unchanged
  // prices; and on 2026-12-30 again for Sonnet 5.6 and Opus 5.6, which replace 5.5 — both
  // at their predecessor's price, the other prices unchanged. Served through the Messages API
  // (providers/anthropic.ts). Thinking is adaptive and always on for these models, and the 2026-10-21 API
  // version rejects sampling parameters — so temperature stays null, as on their OpenRouter rows.
  //
  // Prices: standard tier, global inference. Cache reads differ by model (Fable 0.025×, Opus and Sonnet
  // 0.05×, Haiku 0.1× of input); cache writes cost ANTHROPIC_CACHE_WRITE_FACTOR × input. Haiku 5.5 is the
  // one row priced by prompt length (`longPrompt`). `intelligence`, `planTool` and the effort
  // levels are their OpenRouter rows' — the same models, the same readings; Anthropic's `max` is not
  // offered, since only the OpenAI rows have been checked for it so far. `defaultEffort` is what Anthropic's
  // effort page names: medium for all but Fable. Sonnet 5.5 ran at high without a choice; nothing is sent in
  // its place on 5.6, which AA rates at medium well above 5.5 at high (49 against 38, 2026-12-30).
  //
  // Research legs on Sonnet and Haiku run at `high` (`researchEffort`), not the `low` every other row gets. At
  // low both ended a leg after one or two searches and reported a part as "no mass found". Measured on three
  // bills of materials and four web questions, Haiku at high searched about twice as often (a median of three
  // to five searches per leg), opened pages, worked masses out from dimensions and density where none was
  // published, and returned twice the findings — at about twice the cost (at most 2.8× for one call) and a
  // minute instead of twenty seconds per call. Sonnet searched more too, at 1.4 to 3.8 times the cost. That was
  // Sonnet 5.5; 5.6 takes the setting over unmeasured. Opus is unmeasured and keeps `low`; so do the
  // OpenRouter routes to the same models.
  {
    id: 'claude-sonnet-5-6',
    provider: 'anthropic',
    pricing: { input: 2, cachedInput: 0.1, output: 10 },
    label: 'Claude Sonnet 5.6 (Anthropic)',
    descriptor: 'top tier, mid price (default)',
    temperature: null,
    intelligence: 59,
    vision: true,
    planTool: false,
    contextTokens: 1000000,
    explicitCache: true,
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh'],
    defaultEffort: 'medium',
    researchEffort: 'high'
  },
  {
    // Anthropic requires 30-day retention for Opus 5.6 and Fable 5.2 (its "Covered Models"); the other rows
    // fall under its standard terms. PRIVACY.md says so. An organisation with a zero-retention agreement
    // that does not extend to them gets a 400. Opus 5.5, which it replaces at the same price, was no such
    // model.
    id: 'claude-opus-5-6',
    provider: 'anthropic',
    pricing: { input: 4, cachedInput: 0.2, output: 20 },
    label: 'Claude Opus 5.6 (Anthropic)',
    descriptor: 'highest intelligence score, upper-mid price',
    temperature: null,
    intelligence: 65,
    vision: true,
    planTool: false,
    contextTokens: 1000000,
    explicitCache: true,
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh'],
    defaultEffort: 'medium'
  },
  {
    // Kept for 30 days, like Opus 5.6 above. Replaces Fable 5.1, and is
    // cheaper than it was ($8/$40 against $10/$50; cache reads still 0.025× of input).
    id: 'claude-fable-5-2',
    provider: 'anthropic',
    pricing: { input: 8, cachedInput: 0.2, output: 40 },
    label: 'Claude Fable 5.2 (Anthropic)',
    descriptor: 'top tier, priciest',
    temperature: null,
    intelligence: 62,
    vision: true,
    planTool: false,
    contextTokens: 1000000,
    explicitCache: true,
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh'],
    defaultEffort: 'high'
  },
  {
    id: 'claude-haiku-5-5',
    provider: 'anthropic',
    pricing: { input: 0.1, cachedInput: 0.01, output: 0.5 },
    longPrompt: { above: 100_000, input: 0.5, cachedInput: 0.05, output: 2.5 },
    label: 'Claude Haiku 5.5 (Anthropic)',
    descriptor: 'cheapest, strongest at that price',
    temperature: null,
    intelligence: 34,
    vision: true,
    planTool: true,
    contextTokens: 1000000,
    explicitCache: true,
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh'],
    defaultEffort: 'medium',
    researchEffort: 'high'
  },

  // --- Direct-Mistral catalogue (Settings → AI → provider 'Mistral') ------------------------------
  //
  // Verified on 2026-12-03 against Mistral's model pages, its reasoning guide and its pricing page
  // (docs.mistral.ai). Served through Chat Completions (providers/mistral.ts) — the endpoint Mistral's
  // zero retention covers; a research leg's web search goes through the Conversations API instead
  // (mistralSearch.ts). Mistral serves Z.ai's GLM and DeepSeek's V4.1 Flash on its own servers, "without
  // Mistral modifications", under ids of its own (`zai-glm-…`, `deepseek-…`).
  //
  // Prices: standard tier, as published — the EU endpoint the requests go to bills 10 % more, which the
  // transport adds (MISTRAL_EU_PRICE_FACTOR); a research leg's web search runs at the global endpoint. The cached
  // price is Mistral's own per row: 10 % of input as a rule, 20 % on GLM 5.3 Flash, about 2 % on DeepSeek.
  // `intelligence`, `planTool` and `temperature` are the OpenRouter rows' — the same models, the same
  // readings — except GLM 5.4's temperature: Z.ai recommends 1 for it, as for GLM 5.3, but this route has
  // never been sent one, so it stays omitted here. No row says "slow": that word needs our own runs,
  // and the ones behind Large 4's OpenRouter row are not runs of this route.
  //
  // Effort levels as the API took them on 2026-12-03, every level of the vocabulary sent to every row:
  // Large 4 low | medium | high (default high, as documented), GLM 5.3 and its Flash low | high | max (the
  // rest answered 400 with the supported list), DeepSeek none | low | high | xhigh | max, and without a
  // level it does not think at all (no reasoning tokens on three prompts, as with `none`). GLM 5.4 took
  // all seven without complaint, so it is offered its family's ladder rather than levels it may only map.
  //
  // Web search (Conversations API, research legs only) took Large 4 and GLM 5.3; GLM 5.3 Flash, GLM 5.4 and
  // DeepSeek answered "does not support builtin connectors" (2026-12-03) — hence `webSearch: false`.
  {
    id: 'mistral-large-4-0',
    provider: 'mistral',
    pricing: { input: 0.7, cachedInput: 0.07, output: 2.1 },
    label: 'Mistral Large 4 (Mistral)',
    descriptor: "Mistral's own · open weight · cheap",
    temperature: null,
    intelligence: 24,
    vision: true,
    planTool: true,
    contextTokens: 1048576,
    reasoningEfforts: ['low', 'medium', 'high'],
    defaultEffort: 'high'
  },
  {
    id: 'zai-glm-5-3',
    provider: 'mistral',
    pricing: { input: 1.4, cachedInput: 0.14, output: 4.4 },
    label: 'GLM 5.3 (Z.AI, on Mistral)',
    descriptor: 'open weight',
    temperature: 1.0,
    intelligence: null,
    vision: false,
    planTool: true,
    contextTokens: 1048576,
    reasoningEfforts: ['low', 'high', 'max']
  },
  {
    // Z.ai's newest, the first on its Loop Transformer architecture, and the highest-rated row here (37).
    // Its weights are announced, not yet published, so it does not say "open weight".
    id: 'zai-glm-5-4',
    provider: 'mistral',
    pricing: { input: 1.4, cachedInput: 0.14, output: 4.4 },
    label: 'GLM 5.4 (Z.AI, on Mistral)',
    descriptor: 'highest-rated here · newest GLM (default)',
    temperature: null,
    intelligence: 37,
    vision: true,
    planTool: true,
    contextTokens: 1048576,
    reasoningEfforts: ['low', 'high', 'max'],
    webSearch: false
  },
  {
    id: 'zai-glm-5-3-flash',
    provider: 'mistral',
    pricing: { input: 0.15, cachedInput: 0.03, output: 0.5 },
    label: 'GLM 5.3 Flash (Z.AI, on Mistral)',
    descriptor: 'cheapest here · open weight',
    temperature: null,
    intelligence: 26,
    vision: true,
    planTool: true,
    contextTokens: 1048576,
    reasoningEfforts: ['low', 'high', 'max'],
    webSearch: false
  },
  {
    // A Public Preview at Mistral: outside zero retention, and Mistral may train on what a preview model
    // receives, with no opt-out (help.mistral.ai, checked 2026-12-03). The descriptor says so where the
    // model is chosen, and no role defaults to it.
    id: 'deepseek-v4-1-flash-1017',
    provider: 'mistral',
    pricing: { input: 0.3, cachedInput: 0.007, output: 1.2 },
    label: 'DeepSeek V4.1 Flash (on Mistral)',
    descriptor: 'very cheap · open weight · preview: Mistral may train on it',
    temperature: 1.0,
    intelligence: 31,
    vision: true,
    planTool: true,
    contextTokens: 1048576,
    reasoningEfforts: ['none', 'low', 'high', 'xhigh', 'max'],
    defaultEffort: 'none',
    webSearch: false
  },

  // --- Direct-OpenAI catalogue (Settings → AI → provider 'OpenAI') --------------------------------
  //
  // The GPT-6 line as OpenAI's docs recommend it, verified against developers.openai.com/api/docs/models
  // on 2026-12-13: 6.3 Astra (flagship), 6.2 Sol (the balance of cost and intelligence), 6.1 Terra (the
  // middle tier, below Sol in price) and 6 Luna (cheap, high volume) — each tier in its newest revision.
  // Every GPT-6 API id carries its name. All four: 1,050,000-token context, text+image input, reasoning
  // models — which in this catalogue means temperature stays null (calibrated to their own defaults).
  //
  // `explicitCache` stays unset: OpenAI caches prompt prefixes automatically, and agent.test.ts
  // holds that only Anthropic entries mark cache breakpoints explicitly.
  //
  // Pricing checked against OpenAI's docs on 2026-12-13 (Standard tier). Cache reads are 0.05× input on
  // Astra, Sol and Terra and 0.1× on Luna. A token written to the cache costs OPENAI_CACHE_WRITE_FACTOR ×
  // input in place of the input price (OPENAI_CACHE_WRITE_12H_FACTOR × for a 12-hour entry), and the usage
  // reports the written tokens, so providers/openai.ts prices them as reported.
  // A prompt above 272K input tokens ("Long" on the page) is billed at the `longPrompt` prices for the
  // whole request: 2× input and cached input, 1.5× output. A chat under OpenAI is compacted only at about
  // half of its 1.05M window, so long sessions do cross it.
  //
  // The same models are also in the OpenRouter list above, under OpenRouter's ids — that is not a
  // duplicate, it is the other route to them, and the table only ever shows the active provider's
  // half.
  //
  // `intelligence` comes from the Artificial Analysis pull like every other row (see the
  // ratings block in the header), not from a separate reading.
  //
  // Effort levels and defaults per model page and reasoning guide (developers.openai.com/api/docs/models/…,
  // …/guides/reasoning; checked 2026-12-13): 6.3 Astra takes low | medium | high | xhigh | max; 6.2 Sol
  // rejects `none`, and its page lists nothing else, so it offers what OpenRouter lists for it — the same
  // five; Terra and Luna take `none` too. None takes `minimal`. The docs name `medium` as the default for
  // Terra and Luna and name none for 6.3 Astra and 6.2 Sol, so those two rows carry no `defaultEffort`.
  {
    id: 'gpt-6.3-astra',
    provider: 'openai',
    pricing: { input: 8, cachedInput: 0.4, output: 40 },
    longPrompt: { above: 272_000, input: 16, cachedInput: 0.8, output: 60 },
    label: 'GPT-6.3 Astra (OpenAI)',
    descriptor: 'strongest (OpenAI), priciest',
    temperature: null,
    intelligence: 61,
    vision: true,
    planTool: false,
    contextTokens: 1050000,
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh', 'max']
  },
  {
    id: 'gpt-6.2-sol',
    provider: 'openai',
    pricing: { input: 2, cachedInput: 0.1, output: 10 },
    longPrompt: { above: 272_000, input: 4, cachedInput: 0.2, output: 15 },
    label: 'GPT-6.2 Sol (OpenAI)',
    descriptor: 'strong, mid price (default)',
    temperature: null,
    intelligence: 54,
    vision: true,
    planTool: false,
    contextTokens: 1050000,
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh', 'max']
  },
  {
    id: 'gpt-6.1-terra',
    provider: 'openai',
    pricing: { input: 1, cachedInput: 0.05, output: 5 },
    longPrompt: { above: 272_000, input: 2, cachedInput: 0.1, output: 7.5 },
    label: 'GPT-6.1 Terra (OpenAI)',
    descriptor: 'strong, low-mid price',
    temperature: null,
    intelligence: 47,
    vision: true,
    planTool: false,
    contextTokens: 1050000,
    reasoningEfforts: ['none', 'low', 'medium', 'high', 'xhigh', 'max'],
    defaultEffort: 'medium'
  },
  {
    id: 'gpt-6-luna',
    provider: 'openai',
    pricing: { input: 0.1, cachedInput: 0.01, output: 0.5 },
    longPrompt: { above: 272_000, input: 0.2, cachedInput: 0.02, output: 0.75 },
    label: 'GPT-6 Luna (OpenAI)',
    descriptor: 'cheapest',
    temperature: null,
    intelligence: 24,
    vision: true,
    planTool: true,
    contextTokens: 1050000,
    reasoningEfforts: ['none', 'low', 'medium', 'high', 'xhigh', 'max'],
    defaultEffort: 'medium',
    // The chat floor of its OpenRouter row, for the same measured reason (models.ts).
    minChatEffort: 'high',
    minChatEffortNote: LUNA_CHAT_EFFORT_NOTE
  },

  // --- Direct-Google catalogue (Settings → AI → provider 'Google') ------------------------------
  //
  // Verified against ai.google.dev/gemini-api/docs (models, thinking, pricing) on 2026-12-21, and the ids
  // against the API's own model list (Helium's that day, the others' on 2026-12-13). Served through the
  // Interactions API (providers/google.ts). Every chat row is a reasoning model whose sampling parameters
  // Google says to remove, and the Interactions API has no temperature field at all — so temperature
  // stays null, as on their OpenRouter rows. Thinking levels per Google's table: low, medium and high on
  // all three, `xhigh` on Neon and Helium, and `minimal` on Helium alone. On Neon and Carbon `minimal` is
  // an error (OpenRouter maps it, Google direct does not), so only Helium offers it here. The defaults
  // are Google's: high on Neon and Helium, medium on Carbon.
  //
  // Gemini 4 Argon is gone: Google has deprecated it and routes its requests to Carbon, at Carbon's
  // price, from 2026-12-15. Gemini 3.8 Flash went next, as from 2027-01-01 it costs what the Gemini 4
  // workhorse costs at a far lower rating. Gemini 4 Hydrogen, that workhorse, gave way to its successor
  // Gemini Helium (released 2026-12-18) at the same price. Only Helium runs on a free-tier key; Neon and
  // Carbon need a paid one.
  //
  // `intelligence` is the OpenRouter rows' figure: the same model, the same AA reading.
  // Prices: Google's paid tier, standard (not batch, not flex). Cached reads are implicit caching (5 %
  // of input on Gemini 4); explicit context caching and its storage fee are not used. From 2027-01-12
  // Google also bills cache WRITES on every Gemini 4 row, Helium included (Google's caching page lists it
  // among them), at GOOGLE_CACHE_WRITE_FACTOR × input; the usage does not report them, so the rows carry
  // the day (`cacheWritesFrom`) and providers/google.ts books them by the rule beside that constant.
  {
    id: 'gemini-4-neon',
    provider: 'google',
    pricing: { input: 3, cachedInput: 0.15, output: 15 },
    cacheWritesFrom: '2027-01-12',
    label: 'Gemini 4 Neon (Google)',
    descriptor: 'strongest (Google), paid keys only',
    temperature: null,
    intelligence: 59,
    vision: true,
    planTool: false,
    contextTokens: 1048576,
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh'],
    defaultEffort: 'high'
  },
  {
    id: 'gemini-4-carbon',
    provider: 'google',
    pricing: { input: 4, cachedInput: 0.2, output: 20 },
    cacheWritesFrom: '2027-01-12',
    label: 'Gemini 4 Carbon (Google)',
    descriptor: 'top tier, paid keys only · Neon scores higher',
    temperature: null,
    intelligence: 55,
    vision: true,
    planTool: false,
    contextTokens: 1048576,
    // Half the other rows' output limit, per the API's own model record (outputTokenLimit, 2026-12-13).
    maxOutputTokens: 32768,
    reasoningEfforts: ['low', 'medium', 'high'],
    defaultEffort: 'medium'
  },
  {
    id: 'gemini-helium',
    provider: 'google',
    pricing: { input: 1.5, cachedInput: 0.075, output: 7.5 },
    cacheWritesFrom: '2027-01-12',
    label: 'Gemini Helium (Google)',
    descriptor: 'top tier, low-mid price (default)',
    temperature: null,
    intelligence: 55,
    vision: true,
    planTool: false,
    contextTokens: 1048576,
    reasoningEfforts: ['minimal', 'low', 'medium', 'high', 'xhigh'],
    defaultEffort: 'high'
  },
  {
    // Speech-to-text only (voice input under the Google provider, see GOOGLE_STT_MODEL). Billed per
    // token like the chat rows — audio in at $2/1M (32 tokens a second, ≈ $0.004 a minute), text out
    // at $12/1M. Chosen over sending the audio to Flash: on the same German test recording it got the
    // sentence nearly right where Flash invented one.
    id: 'gemini-3.5-transcribe',
    provider: 'google',
    pricing: { input: 2, cachedInput: 2, output: 12 },
    label: 'Gemini 3.5 Transcribe (Google)',
    descriptor: 'voice transcription',
    temperature: null,
    intelligence: null,
    vision: false,
    selectable: false
  }
]
