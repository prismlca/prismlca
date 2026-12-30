/**
 * The models PrismLCA reaches through OpenRouter — the OpenRouter half of the catalogue. Their prices
 * arrive live from OpenRouter (openrouterListings.ts), so unlike the rows in directModels.ts they carry
 * none. What each field means, how the ratings and temperatures were read, and the rules for the
 * descriptor words are documented with the `AiModel` type in models.ts; the display order is derived
 * there too, so new entries go wherever they read best next to their neighbours' comments.
 *
 * The same models a vendor also serves directly appear again in directModels.ts under that vendor's
 * ids — not a duplicate, the other route to them; the table only ever shows the active provider's half.
 */
import { LUNA_CHAT_EFFORT_NOTE } from './directModels'
import type { AiModel } from './models'

/**
 * What OpenRouter's **Stealth Program** costs you, measured on Ox Alpha (2026-08-25/26) and kept
 * here because the next cloaked model will raise the same two questions. Its own entry is gone — the
 * endpoint began answering 404 mid-run on 2026-08-26 with "This model was ZAI's GLM-5.3 Flash", and
 * a dead id in the picker costs a paid run to discover.
 *
 * 1. **The provider keeps your prompts, and the ZDR switch does not stop it.** The per-model page
 *    said "retained by the provider and are not used for training" — retained, by a company whose
 *    identity is withheld. Unlike the `:free` endpoints that `data_collection: 'deny'` blocks
 *    outright (see Nemotron), a probe with that setting answered **200**. So Settings → AI offers no
 *    cover on a stealth endpoint, and a PrismLCA prompt can carry licensed ecoinvent data. The generic
 *    Stealth EULA (openrouter.ai/terms/stealth §1) describes collection "for use in Stealth Model
 *    training" while the per-model page was narrower — they are not the same document, and the next
 *    one has to be read again.
 * 2. **Web search works, and it is what you pay for.** PrismLCA's web tools are OpenRouter's own server
 *    tools and need nothing from the model but `tools` support. A probe answered from a live search
 *    with citations at **$0.007 for one web_search request — the search, not the inference, which
 *    was free.** That measurement is the whole of V244: a modelling run on the free endpoint billed
 *    0.217 $ while its report-writing calls billed nothing, and the difference was six
 *    `research_web` legs, booked against the model's name in `ai-usage.json`.
 */
export const OPENROUTER_MODELS: AiModel[] = [
  {
    // Replaces Sonnet 5.5 (59 against its 52), at the same price. Five endpoints — Anthropic, AWS, Azure,
    // Bedrock, Vertex — all paid; Bedrock and Vertex are zero-retention (checked 2026-12-30).
    id: 'anthropic/claude-sonnet-5.6',
    label: 'Sonnet 5.6 (Claude)',
    descriptor: 'top tier, mid price',
    temperature: null,
    intelligence: 59,
    vision: true,
    planTool: false,
    // A megatoken on every OpenRouter endpoint. It matters beyond display: `compactThreshold`
    // and the tool-result budget are both derived from this number, so an understated window
    // silently shortens every answer.
    contextTokens: 1000000,
    explicitCache: true,
    // Anthropic's effort levels through OpenRouter; `none` is answered with 400 and `minimal` is sent as low.
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh'],
    // One level below Sonnet 5.5's `high`, and still well above it: AA rates 5.6 at medium 49, 5.5 at high 38
    // (2026-12-30). So nothing is sent in its place.
    defaultEffort: 'medium'
  },
  {
    // Replaces Opus 5.5 (65 against its 55, the highest score in the catalogue), at the same price. Four
    // endpoints — Anthropic, AWS, Azure, Vertex — and none of them zero-retention: like Fable 5.2 it is one of
    // Anthropic's "Covered Models", whose prompts are kept for 30 days wherever they are served. So it answers
    // only under the Anthropic exception to the ZDR switch (shared/aiDefaults.ts), which Opus 5.5 did not need
    // (checked 2026-12-30).
    id: 'anthropic/claude-opus-5.6',
    label: 'Opus 5.6 (Claude)',
    descriptor: 'highest intelligence score, upper-mid price',
    temperature: null,
    intelligence: 65,
    vision: true,
    planTool: false,
    contextTokens: 1000000,
    explicitCache: true,
    // The levels as for Sonnet 5.6 above; `max` is listed too and not offered, as on the other Claude rows.
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh'],
    defaultEffort: 'medium'
  },
  {
    // Replaces Fable 5.1 (65 against its 49 on AA's v5 index), and is
    // cheaper than it was ($8/$40 against $10/$50). Four endpoints at that price — Anthropic, Azure, Bedrock,
    // Vertex — plus Anthropic's priority tier ("fast") at twice it, all paid (checked 2026-11-12).
    // None of them is zero-retention: Anthropic lists Fable 5.2 as a "Covered Model", whose prompts
    // are kept for 30 days on every surface it is offered on. So it answers only under the Anthropic
    // exception to the ZDR switch, as Fable 5.1 did (shared/aiDefaults.ts).
    id: 'anthropic/claude-fable-5.2',
    label: 'Fable 5.2 (Claude)',
    descriptor: 'top tier, premium price',
    temperature: null,
    intelligence: 62,
    vision: true,
    planTool: false,
    contextTokens: 1000000,
    explicitCache: true,
    // Anthropic's effort levels through OpenRouter; `none` is answered with 400 and `minimal` is sent as low.
    // OpenRouter also lists `max`; only the OpenAI rows have been checked for it so far, so it is not offered.
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh'],
    defaultEffort: 'high'
  },
  {
    // The cheapest price class ($0.10/$0.50, the same as GPT-6 Luna) at 34 — ten points
    // above Luna. Privacy as for the other Claude rows: Anthropic, Google, Azure and Bedrock
    // endpoints, all paid.
    id: 'anthropic/claude-haiku-5.5',
    label: 'Haiku 5.5 (Claude)',
    descriptor: 'cheapest, strongest at that price',
    // No `temperature` among its supported parameters, like the other 5.x Claude rows.
    temperature: null,
    intelligence: 34,
    vision: true,
    // On by class, not by vendor: Anthropic's "no checklist" judgement was about its top models, and
    // this row sits in the cheap tier with GPT-6 Luna and DeepSeek V4.1 Flash. Unmeasured, like its class.
    planTool: true,
    contextTokens: 1000000,
    explicitCache: true,
    // Anthropic's effort levels through OpenRouter; `none` is answered with 400 and `minimal` is sent as low.
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh'],
    defaultEffort: 'medium'
  },
  {
    // OpenRouter, not the direct provider: the price arrives live there, and a `provider: 'openai'`
    // entry would have to carry it hand-maintained (see the block at the very top).
    //
    // Replaces GPT-6 Astra (64 against its 57 on AA's v5 index), and cheaper than it was ($8/$40 against
    // $10/$50) — a point below Fable 5.2, at Fable's price. GPT-6.2 Astra, between the two, is skipped: the
    // same price and two points lower on that index. Three OpenRouter endpoints: OpenAI (standard and its
    // priority tier, both zero-retention) and Bedrock, which is not (checked 2026-12-13).
    id: 'openai/gpt-6.3-astra',
    label: 'GPT-6.3 Astra (OpenAI)',
    descriptor: 'top tier, premium price',
    temperature: null,
    intelligence: 61,
    vision: true,
    planTool: false,
    contextTokens: 1050000,
    // OpenAI's model page and reasoning guide: low | medium | high | xhigh | max — no `none`, no
    // `minimal`. OpenRouter's listing (`reasoning.supported_efforts`) has the same five and names
    // `medium` as the default, which OpenAI's page leaves unsaid (both checked 2026-12-13).
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh', 'max'],
    defaultEffort: 'medium'
    // No `explicitCache`: that applies only to Anthropic, OpenAI caches the prefix itself
    // (agent.test.ts checks exactly this — the entry had inherited it from its template).
  },
  {
    // Released 2026-11-18: 59, above Carbon's 55, at $3/$15 against Carbon's $4/$20. Google placed it between
    // Hydrogen and Carbon — "Carbon quality at higher speed and lower cost" — and it overtakes Carbon on AA
    // from high up: at medium it scores 51 to Carbon's 53, at high 57 to Carbon's 55. Five OpenRouter
    // endpoints, all Google's own and paid (Vertex, AI Studio, each with a flex or priority tier; checked
    // 2026-12-13). Privacy for all Google rows: only Google's own endpoints, which log prompts for abuse
    // monitoring — hence the Google exception to the ZDR rule (shared/aiDefaults.ts). Gemini 4 Argon, the
    // flagship before Carbon, is gone: Google has deprecated it and routes its requests to Carbon from
    // 2026-12-15.
    id: 'google/gemini-4-neon',
    label: 'Gemini 4 Neon (Google)',
    descriptor: 'top tier, upper-mid price',
    temperature: null,
    // AA's "(Xhigh)" row, its top effort.
    intelligence: 59,
    vision: true,
    // Off by class: the top tier, with Fable 5.2, Opus 5.6, Astra, Carbon and Helium. Unmeasured.
    planTool: false,
    // All five endpoints report 1,048,576.
    contextTokens: 1048576,
    // Reasoning is mandatory; OpenRouter lists low | medium | high | xhigh, as Google's thinking guide
    // does (`minimal` is an error on every Gemini 4 row but Helium).
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh']
  },
  {
    // Google's "most capable reasoning model" on its pricing page, now $4/$20 — twice what it cost when
    // it went in on 2026-11-12, as Argon's price doubled on 2026-12-01. Neon scores higher from high up
    // for less; Carbon stays because at the effort PrismLCA runs without a choice (medium, OpenRouter's
    // default for both) it is the stronger of the two, 53 to 51.
    // Five endpoints, all Google's own and paid (Vertex, AI Studio, each with a flex or priority tier;
    // checked 2026-12-13). Privacy as for the other Google rows.
    id: 'google/gemini-4-carbon',
    label: 'Gemini 4 Carbon (Google)',
    descriptor: 'top tier, upper-mid price · Neon scores higher',
    temperature: null,
    // AA's "(High)" row, its top effort.
    intelligence: 55,
    vision: true,
    // Off by class: the top tier, with Fable 5.2, Opus 5.6, Astra, Neon and Helium. Unmeasured.
    planTool: false,
    // All five endpoints report 1,048,576.
    contextTokens: 1048576,
    // Reasoning is mandatory, OpenRouter lists low | medium | high, default medium; Google's thinking
    // guide has no `xhigh` for Carbon.
    reasoningEfforts: ['low', 'medium', 'high']
  },
  {
    // The Gemini 4 workhorse (released 2026-12-18), Google's successor to Gemini 4 Hydrogen and the model
    // its docs name for new projects: 55 at $1.50/$7.50, Hydrogen's price, where Hydrogen rates 50.
    // Hydrogen had itself replaced Gemini 3.8 Flash. Five endpoints, all Google's own and paid (Vertex,
    // AI Studio, each with a flex or priority tier; checked 2026-12-21). Privacy as for the other Google
    // rows.
    id: 'google/gemini-helium',
    label: 'Gemini Helium (Google)',
    descriptor: 'top tier, low-mid price',
    temperature: null,
    // AA's "(Xhigh)" row, its top effort.
    intelligence: 55,
    vision: true,
    // Off by class: the top tier, with Fable 5.2, Opus 5.6, Astra, Neon and Carbon. Unmeasured.
    planTool: false,
    // All five endpoints report 1,048,576.
    contextTokens: 1048576,
    // OpenRouter and Google's thinking guide list minimal | low | medium | high | xhigh: of the Gemini 4
    // rows, only Helium takes `minimal`. OpenRouter's default is medium.
    reasoningEfforts: ['minimal', 'low', 'medium', 'high', 'xhigh']
  },
  {
    // The 2026-10-17 snapshot of DeepSeek V4.1 Flash, in place of the first one: a "minor update" by
    // DeepSeek's account, with shorter answers and better agentic scores, and the one DeepSeek's own API
    // serves as `deepseek-flash`. AA rates it 31; the first snapshot it never rated. MIT-licensed weights,
    // takes images. Allowlisted zero-retention endpoints from $0.075/$0.30 (spot and flex tiers) and
    // $0.30/$1.20 at the standard ones (checked 2026-12-13). It is also the writer's cheap fallback.
    id: 'deepseek/deepseek-v4.1-flash-1017',
    label: 'DeepSeek V4.1 Flash',
    descriptor: 'very cheap · open weight',
    temperature: 1.0,
    intelligence: 31,
    vision: true,
    planTool: true,
    // Sixty-three OpenRouter endpoints: 56 report 1,048,576, six 1,000,000 to 1,040,000 and one fringe
    // host 262,144. As with GLM 5.3, the fringe one is not taken; the smallest of the rest is.
    contextTokens: 1000000,
    // DeepSeek documents low | high | max (default high; `none` switches thinking off), and OpenRouter
    // lists the same; `xhigh` is what reaches max through OpenRouter, as on the GLM rows.
    reasoningEfforts: ['low', 'high', 'xhigh']
  },
  {
    // Z.ai's newest flagship (released 2026-12-02), the first on its Loop Transformer architecture and the
    // first GLM flagship that reads images: 37, ten points above GLM 5.3 on AA's v5 index (v5.1 has not rated
    // GLM 5.3), at the same list price ($1.40/$4.40). Twelve OpenRouter endpoints, all at that price; eleven
    // are zero-retention, all but Z.ai's own (checked 2026-12-13). The weights are announced, not yet
    // published, hence no "open weight". Not the review default: unmeasured in our runs, and GLM 5.3 below,
    // the reviewer, is served on the allowlisted hosts from a quarter of this price.
    id: 'z-ai/glm-5.4',
    label: 'GLM 5.4 (Z.AI)',
    descriptor: 'solid, low-mid price',
    temperature: 1.0,
    intelligence: 37,
    vision: true,
    planTool: true,
    // All twelve endpoints report 1,048,576.
    contextTokens: 1048576,
    // Same API as GLM 5.3: low | high | max, reasoning always on; OpenRouter sends `xhigh` as max.
    reasoningEfforts: ['low', 'high', 'xhigh']
  },
  {
    // Replaces GLM 5.2, which it beat on both counts. It is also the model behind the
    // review default below (research moved to GLM 5.3 Flash, with the chat
    // default) — so a swap moves it with it: a default naming a model the catalogue no
    // longer offers is a reference nobody can follow. GLM 5.4 above scored ten points more on AA's v5
    // index at the same list price; on OpenRouter this one is served from $0.35/$1.10 too (checked
    // 2026-12-13). AA's v5.1 has not rated it yet, hence no figure.
    id: 'z-ai/glm-5.3',
    label: 'GLM 5.3 (Z.AI)',
    descriptor: 'open weight · very cheap',
    temperature: 1.0,
    intelligence: null,
    vision: false,
    planTool: true,
    // 20 of 28 OpenRouter endpoints report 1,048,576; three fringe ones serve 262,144 and one
    // 1,310,720. The smallest would be a fivefold understatement here, so this follows the modal
    // value — the same figure the Flash sibling below already carries, for the same distribution.
    contextTokens: 1048576,
    // Z.AI: low | high | max, reasoning always on (`none` is an error); OpenRouter sends `xhigh` as max.
    reasoningEfforts: ['low', 'high', 'xhigh']
  },
  {
    // Kimi K3.1 Pro (released 2026-10-23), post-trained from Kimi K3, in its place: 43, the
    // highest-rated open weight here (Moonshot's own licence), where AA never rated K3 — and cheaper
    // than it was ($2/$10 at the standard endpoints against K3's $3/$15; from $1/$5 on Fireworks' spot
    // tier). Of its 38 OpenRouter endpoints, the allowlisted ones are all zero-retention except
    // Moonshot's own (checked 2026-12-13). Reads images.
    id: 'moonshotai/kimi-k3.1-pro',
    label: 'Kimi K3.1 Pro (Moonshot)',
    descriptor: 'highest-rated open weight · low-mid price',
    temperature: null,
    intelligence: 43,
    vision: true,
    planTool: true,
    // 36 of 38 endpoints report 1,048,576; two fringe ones, neither on the allowlist, serve 770,000. As
    // with GLM 5.3, the fringe is not taken. Without a figure the conservative fallback applied —
    // compaction at ~100k tokens for a model that holds ten times that, which on a long study cuts the
    // history in the middle of the work.
    contextTokens: 1048576,
    // The model card: `reasoning_effort` low | high | max, default max; OpenRouter lists the same plus
    // `none`. `max` itself is not offered (only the OpenAI rows have been checked for it), so "Default"
    // keeps it.
    reasoningEfforts: ['low', 'high']
  },
  {
    // MiniMax's newest, in place of M3: 29.1 against M3's 18.9 when it went in, at a quarter of its price
    // ($0.075/$0.30 against $0.30/$1.20), the same size (about 428B parameters, 23B active) and the same
    // community licence. AA's v5.1 has not rated it yet, hence no figure. Reads images: every endpoint takes
    // multipart input. Eight of its eleven OpenRouter endpoints are zero-retention — all but MiniMax's own,
    // GMICloud and StreamLake (checked 2026-11-12).
    id: 'minimax/minimax-m3.1-flash',
    label: 'MiniMax M3.1 Flash',
    descriptor: 'very cheap · open weight',
    temperature: 1.0,
    intelligence: null,
    vision: true,
    planTool: true,
    // Most endpoints report 1,048,576; StreamLake and inference.net serve 1,000,000, which is also
    // what the card states, so that is the figure taken.
    contextTokens: 1000000,
    // The card: low | medium | high | xhigh | max, reasoning always on. OpenRouter's default is max,
    // which "Default" keeps; `max` itself is not offered — only the OpenAI rows have been checked for it.
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh']
  },
  {
    // The open weights of Qwen3.8 Max, in place of the Max row. `qwen/qwen3.8-max` is served by
    // Alibaba alone, and no Alibaba endpoint is zero-retention, so under the default privacy rule
    // that row answered 404 on every call. This id has four endpoints at the same price, $2/$6 —
    // Novita, Alibaba, SiliconFlow, Venice — three of them zero-retention (all but Alibaba; checked
    // 2026-11-12).
    //
    // What it gives up, per the model card: no image input, so no canvas screenshots, and no
    // non-thinking mode. Under v4.3 AA rated it level with the FIRST Max snapshot (39.9 against
    // 40.2), not with the 0902 one the Max alias serves now (45.4). Whoever wants the Max can add
    // `qwen/qwen3.8-max` under "Add model"; it only answers with the privacy switch off, since no
    // exception covers Qwen.
    id: 'qwen/qwen3.8-2.4t-a95b',
    label: 'Qwen3.8 2.4T A95B (Alibaba)',
    // Not "Qwen3.8 Max": in the picker that read as if this row were the Max itself.
    descriptor: 'open weight · mid price',
    // The card's own recommendation. Sent rather than omitted: with four hosts, an omitted value is
    // whatever each host's server defaults to, not Qwen's.
    temperature: 1.0,
    // Not yet run on v5 or v5.1 (see the ratings block above).
    intelligence: null,
    vision: false,
    planTool: true,
    // Novita and Alibaba 1,000,000, SiliconFlow 1,048,576 — and Venice 262,144, the model's native
    // window, which the card extends to 1,010,000. As with GLM 5.3, the one fringe endpoint
    // is not taken; the smallest of the rest is.
    contextTokens: 1000000,
    // The card: "supported levels are xhigh, medium, and low", xhigh by default; thinking is always on.
    reasoningEfforts: ['low', 'medium', 'xhigh']
  },
  {
    // Xiaomi's top model, added to the catalogue. Checked against the privacy defaults before it went in:
    // all three OpenRouter endpoints are paid (no training-on-prompts free tier for
    // `data_collection: 'deny'` to block), and DeepInfra serves it zero-retention, so the ZDR switch
    // leaves it reachable rather than answering 404. No vendor temperature could be found and it is
    // a reasoning model, so the parameter is omitted — the catalogue's reasoning-model rule.
    id: 'xiaomi/mimo-v2.6-pro',
    label: 'MiMo-V2.6-Pro (Xiaomi)',
    descriptor: 'open weight · very cheap',
    temperature: null,
    intelligence: 27,
    vision: true,
    planTool: true,
    // Three endpoints, 1,048,576 to 1,050,000; the smallest, per the convention above.
    contextTokens: 1048576
  },
  {
    // Tencent's Hy4, on OpenRouter since 2026-11-04 — the successor of the Hy3 that once held the
    // writer's fallback. 32, second only to Haiku 5.5 among the rows under $1 input, and it takes
    // images. Three endpoints (checked 2026-12-13): Tencent's own (fp4-quantised, $0.42/$1.25), which has
    // left OpenRouter's zero-retention list, and DeepInfra and Together ($0.83/$2.50), which are on it —
    // so under the ZDR switch it runs on those two, at twice the price it went in at. Hy4 Flash, a
    // quarter of its size, scores 22 and is not offered: GLM 5.3 Flash and GPT-6 Luna score more for
    // about as little. The weights are announced but not yet published,
    // hence no "open weight". No vendor temperature is stated and it is a reasoning model, so the
    // parameter is omitted — the catalogue's reasoning-model rule. Its prompt cache misses once early in
    // most runs, when the prompt first passes about 32k tokens: that round reads no more than a cold first
    // round does (0 to 512 tokens), by all appearances on another server — the chat's request only grows at
    // its end there (requestPrefix.test.ts), and a `prompt_cache_key` changed nothing in a measurement.
    id: 'tencent/hy4',
    label: 'Hy4 (Tencent)',
    descriptor: 'solid, cheap, slow',
    temperature: null,
    intelligence: 32,
    vision: true,
    // On by class: the cheap tier, with Haiku 5.5, GPT-6 Luna and the GLM rows. In three long modelling
    // runs it closed every plan, at three or four plan calls a run, but kept it current in only one: in the
    // other two the list stood still for 38 and 43 calls and was ticked off at the end. No run without the
    // list to compare with, so whether it helps this model is unmeasured. With the reminder (planReminder.ts),
    // one run of 100 calls: it updated on its own only at the start, then answered each of three reminders with
    // the very next call, the list moving on every time — the first time three steps at once.
    planTool: true,
    // All three endpoints report 1,048,576.
    contextTokens: 1048576,
    // Reasoning is optional: OpenRouter lists none | low | high, default high.
    reasoningEfforts: ['none', 'low', 'high']
  },
  {
    // Mistral's open-weight frontier model (about 1T parameters, 49B active; Mistral Ecosystem Open
    // Weight Licence), $0.70/$2.10, reads images. Served by Mistral alone, through two OpenRouter
    // endpoints, both on the zero-retention list — `mistral/zdr` and `mistral/eu`, which runs in the EU
    // (checked 2026-11-12) — so the ZDR switch and the provider allowlist leave it reachable. No vendor
    // temperature is published and reasoning is always on, so the parameter is omitted — the catalogue's
    // reasoning-model rule. Its prompt cache is not one store: in eight runs of one modelling task
    // (2026-11-18, 133 rounds) a round now and then hit an older state of the conversation — round 10 the
    // prompt of round 3 — pinned to `mistral/eu` (2 of 47 rounds), to `mistral/zdr` (4 of 32) and
    // unpinned (2 of 54) alike, so a pinned endpoint would cost availability and fix nothing. Mistral's own
    // hint, the routing key sent again as `prompt_cache_key`, showed no reliable effect when the first rounds
    // of a run were replayed 12 times each way (20 of 24 small steps hit with it, 16 of 24 without). The run
    // bar names such a round (cacheWatch.ts, "partial"). Apart from that, nearly every run misses it entirely
    // once, when the prompt first passes about 32k tokens — with or without the key, and although the chat's
    // request only grows at its end there (requestPrefix.test.ts): by all appearances another server.
    id: 'mistralai/mistral-large-4-0',
    label: 'Mistral Large 4',
    descriptor: 'European lab · open weight · slow',
    temperature: null,
    // AA's "(High)" row, its top effort and Mistral's own recommendation.
    intelligence: 24,
    vision: true,
    // On by class: the open-weight tier, with the GLM, Kimi and MiniMax rows. In three long modelling
    // runs it closed every plan, at three or four plan calls a run, but kept it current in only one: in the
    // other two the list stood still for 64 and 72 calls and was ticked off at the end. No run without the
    // list to compare with, so whether it helps this model is unmeasured.
    planTool: true,
    // `mistral/zdr` reports 1,048,576, `mistral/eu` 524,288; the smaller is taken so the figure holds
    // whichever one routing picks (the convention the Kimi entry states).
    contextTokens: 524288,
    // Mistral's ladder for Large 4 only: low | medium | high, default high; it takes no `none` or
    // `xhigh` (docs.mistral.ai, reasoning).
    reasoningEfforts: ['low', 'medium', 'high']
  },
  {
    // Ox Alpha, unmasked. It ran in OpenRouter's stealth programme until 2026-08-26, when the
    // endpoint began answering 404 mid-run with "This model was ZAI's GLM-5.3 Flash" — sixteen of
    // them inside one report run, which is why the retired id is gone rather than kept as an alias:
    // a dead model in the picker costs a paid run to discover.
    //
    // One number from its two live runs under the old name is worth carrying over: the stealth
    // endpoint billed 0.217 $ for a modelling run whose report-writing calls cost nothing, which was never
    // the model's own price — it was the web-search plugin inside `research_web`, booked against the model
    // (V244).
    //
    // Reasoning is mandatory and the vendor recommends effort "max", so temperature stays null — the
    // same choice as Kimi K3. Its full sibling GLM 5.3 above is the stronger of the two.
    id: 'z-ai/glm-5.3-flash',
    label: 'GLM 5.3 Flash (Z.AI)',
    descriptor: 'lowest price here · open weight',
    temperature: null,
    intelligence: 26,
    vision: true,
    planTool: true,
    contextTokens: 1048576,
    // Same API as its sibling above: low | high | max, never off.
    reasoningEfforts: ['low', 'high', 'xhigh']
  },
  {
    // Amazon's open-weight model (released 2026-12-01; Amazon's own licence, free for commercial use
    // under an acceptable-use policy), built for agents and software work: about 1.1T parameters, 55B
    // active, text only — so no canvas screenshots. 38, between Haiku 5.5 and GLM 5.4, at $1/$3. Fifteen
    // OpenRouter endpoints, but only Amazon Bedrock's two (global $1/$3, US $1.10/$3.30) are on the
    // provider allowlist, and both are zero-retention (checked 2026-12-13); the rest are smaller hosts
    // we have no runs on.
    id: 'amazon/ergo-1.0',
    label: 'Ergo (Amazon)',
    descriptor: 'open weight · low-mid price',
    // The model card's recommendation (top_p 0.99).
    temperature: 1.0,
    intelligence: 35,
    vision: false,
    // On by class: the open-weight tier, with the GLM, Kimi and MiniMax rows. Unmeasured.
    planTool: true,
    // Bedrock's two endpoints report 1,048,568, eight tokens under the card's 1,048,576; the figure
    // the allowlist leaves is taken.
    contextTokens: 1048568
    // No `reasoningEfforts`: Ergo always reasons at one fixed effort (model card), and OpenRouter's
    // listing takes no `reasoning_effort` for it.
  },
  {
    // StepFun's flagship (released 2026-11-30), in place of Step 5 Preview, which it beat by eleven points on
    // AA's v5 index with about half the output tokens per task: a mixture of experts of 600B parameters, 27B
    // active, that reads images and video. 37, level with GLM 5.4, at $1/$2.70. Two OpenRouter
    // endpoints at that price: Together, which is zero-retention and on the provider allowlist, and StepFun's
    // own (fp8), which is neither (checked 2026-12-13) — so it runs on Together. The Preview's weights are
    // published under StepFun's own licence; Step 5's are not yet (the Hugging Face repo OpenRouter links to
    // is not public), hence no "open weight". Not a default for any role: unmeasured in our runs.
    id: 'stepfun/step-5',
    label: 'Step 5 (StepFun)',
    descriptor: 'solid, low-mid price',
    // StepFun states no value for Step 5, and its own client guides say to leave temperature at the
    // default; only the Preview's card named one (1.0, top_p 0.95). A reasoning model without a stated
    // vendor value → omitted, the catalogue's rule.
    temperature: null,
    intelligence: 37,
    vision: true,
    // On by class: the tier of GLM 5.4 and Ergo. Unmeasured.
    planTool: true,
    // Together reports 1,048,576, StepFun's own endpoint and its docs 1,000,000; the smaller is taken so
    // the figure holds whichever one routing picks.
    contextTokens: 1000000,
    // StepFun's docs: low | medium | high | xhigh | max, reasoning always on; OpenRouter lists the same
    // five with max as its default, which "Default" keeps. `max` itself is not offered — only the OpenAI
    // rows have been checked for it.
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh']
  },
  {
    // The GPT-6 family through OpenRouter, alongside the direct-OpenAI rows further down: the same
    // models, reachable without a second key and with the price coming live instead of hand-kept.
    // GPT-6.3 Astra sits further up. The line as OpenAI's docs recommend it (checked 2026-12-13): 6.3
    // Astra, 6.2 Sol, 6.1 Terra and 6 Luna — each tier in its newest revision, and none newer.
    //
    // Both routes cost the same since the 6.x generation (checked 2026-12-13) — the half-price Sol on
    // OpenRouter was a GPT-5.6 oddity. What still differs: the direct route reports no `usage.cost`, so
    // its ledger entries are computed from the hand-kept table rather than billed.
    //
    // No `explicitCache`: only Anthropic takes a cache breakpoint from us (agent.test.ts holds it).
    //
    // 6.2 Sol replaces 6.1 Sol (57 against 55 on AA's v5 index) at the same price ($2/$10), and it takes
    // over as the chat default. Six endpoints: OpenAI's three (standard, priority, ultrafast) and Azure are
    // zero-retention, Vertex and Bedrock are not (checked 2026-12-13).
    id: 'openai/gpt-6.2-sol',
    label: 'GPT-6.2 Sol (OpenAI)',
    descriptor: 'strong, mid price (default)',
    temperature: null,
    intelligence: 54,
    vision: true,
    planTool: false,
    contextTokens: 1050000,
    // OpenRouter's listing: low | medium (the default) | high | xhigh | max. OpenAI's model page says the
    // API rejects `none` and leaves the rest to the listing (checked 2026-12-13).
    reasoningEfforts: ['low', 'medium', 'high', 'xhigh', 'max'],
    defaultEffort: 'medium'
  },
  {
    // GPT-6.1 Terra (released 2026-10-26), OpenAI's middle tier, new here: 47 at $1/$5 — seven points
    // below 6.2 Sol at half its price, and 23 above Luna. Endpoints: OpenAI (with flex and priority
    // tiers) and Azure, zero-retention; Vertex, not (checked 2026-12-13).
    id: 'openai/gpt-6.1-terra',
    label: 'GPT-6.1 Terra (OpenAI)',
    descriptor: 'strong, low-mid price',
    temperature: null,
    intelligence: 47,
    vision: true,
    // Off by class: the strong tier, with Sol. Unmeasured.
    planTool: false,
    contextTokens: 1050000,
    // OpenAI's model page and OpenRouter's listing agree: none | low | medium (the default) | high |
    // xhigh | max — no `minimal` (checked 2026-12-13).
    reasoningEfforts: ['none', 'low', 'medium', 'high', 'xhigh', 'max'],
    defaultEffort: 'medium'
  },
  {
    id: 'openai/gpt-6-luna',
    label: 'GPT-6 Luna (OpenAI)',
    descriptor: 'cheapest',
    temperature: null,
    intelligence: 24,
    vision: true,
    planTool: true,
    contextTokens: 1050000,
    // OpenAI's model page and OpenRouter's listing agree: none | low | medium (the default) | high |
    // xhigh | max — no `minimal` (checked 2026-12-13).
    reasoningEfforts: ['none', 'low', 'medium', 'high', 'xhigh', 'max'],
    defaultEffort: 'medium',
    // As the chat model only from `high` up. Measured on one study: at medium it built one to five
    // processes and no scenarios, at high six processes, four scenarios and its own reviews (V486).
    // Research, review, writer and matching keep every level.
    minChatEffort: 'high',
    minChatEffortNote: LUNA_CHAT_EFFORT_NOTE
  },
  {
    // Speech-to-text only (voice input) — listed for cost transparency, no chat ratings apply.
    id: 'openai/whisper-large-v3',
    label: 'Whisper large-v3 (OpenAI)',
    descriptor: 'voice transcription',
    temperature: null,
    intelligence: null,
    vision: false,
    selectable: false
  }
]
