/**
 * Research sub-agent.
 *
 * The architectural idea in one line: **a sub-agent is just a tool whose implementation happens to
 * be another LLM loop.** The main chat loop stays exactly as it is — no orchestrator, no framework,
 * no second runtime.
 *
 * Why a sub-agent earns its keep for research (and almost nowhere else in PrismLCA):
 *   - it needs NO internal tools, only web search ⇒ read-only, it cannot touch the user's model;
 *   - it produces a lot of junk context (many pages, dead ends) ⇒ isolating that from the main
 *     conversation is the whole point — the parent only ever sees the compact result;
 *   - per-item questions run in PARALLEL;
 *   - the answer is verifiable (mass balance + mandatory sources).
 */
import type { ReasoningEffort } from '../../shared/aiDefaults'
import { CitationBook, isProviderLink, urlKey, type Evidence } from './citationBook'
import { AiProviderError, type ChatMessage, type Citation, type WebSearch } from './providers/types'
import { aiWarn } from './aiLog'
import { findModel, modelBelongsTo } from './models'
import { providerDefaults } from './roleDefaults'
import { getActiveProvider } from './providers/state'
import { collectText } from './stream'
import { WEB_TEXT_RULE_LEG, evidenceNote } from './webContent'
import {
  CHECK_SYSTEM,
  applyChecks,
  checkCandidates,
  checkNote,
  checkQuestion,
  excludedHosts,
  parseChecks,
  statementOf,
  type FigureCheck,
  type WebCheckRecord
} from './webCheck'

/**
 * Default for the research legs when Settings → AI → Models leaves "Research model" empty.
 * Cheap with solid synthesis; web search costs ~$0.005/request. These legs bill under THIS model in
 * the cost table, not under the chat model — which is why the setting exists and says so.
 */
export const RESEARCH_MODEL = providerDefaults('openrouter').research
/** A research leg may take a few web round-trips, but must never run away. */
const MAX_RESEARCH_ROUNDS = 6

/**
 * Wall-clock ceiling for one leg. Rounds alone did not bound anything: a single request that never
 * finishes is one round, and in a live run that was 34 minutes of a `research_bom` with no
 * progress, no log line and no way out but Stop — which discards the whole turn, research included.
 *
 * Six minutes is generous for a handful of web round-trips and short enough that a hung provider costs
 * a leg rather than an evening. The client's own stall detector catches a dead stream sooner; this
 * catches the other shape, a stream that dribbles forever without ever finishing. Raised from five
 * alongside the sharper levers against the failure that actually eats budgets: legs run
 * at low reasoning effort (except on the rows that measurably need more, `legEffort`), are told their
 * budget, and write findings as they go — the ceiling is the backstop, not the plan.
 */
const LEG_BUDGET_MS = 360_000

/**
 * Budget for the one retry a timed-out leg gets. Deliberately a fraction of the full one: the retry
 * asks for a single sourced number rather than a survey, so if THAT cannot land in 90 seconds the
 * question is not going to be answered by waiting longer — and the parent is already several minutes
 * into a call whose other legs have long finished.
 */
export const RETRY_BUDGET_MS = 90_000

/** The figure check's ceiling on web lookups per tool: about one search per figure it takes, and one more. */
const CHECK_LOOKUPS = 4

/** How long a leg's request may keep trying after the provider failed: below both budgets above. */
const LEG_RETRY = { busyMs: 60_000, offlineMs: 60_000 }

/** Books a request's usage. Research legs run on their OWN model and web search bills per request
 *  (~$0.005), so without this sink a turn's real cost stayed invisible — and the caller's cost limit
 *  could not see it either. */
export type CostSink = (
  modelId: string,
  u: { cost?: number; prompt?: number; cached?: number; completion?: number }
) => void

export interface ResearchOpts {
  /** The question, phrased so the answer can be checked (ask for units and sources). */
  question: string
  /** System framing for this leg. */
  system: string
  model?: string
  signal?: AbortSignal
  onCost?: CostSink
  /** Wall-clock ceiling for this leg; defaults to LEG_BUDGET_MS. */
  budgetMs?: number
  /** One line about what this leg is doing, for the parent's trace. */
  onProgress?: (note: string) => void
  /** Restrict the provider's web search to these hosts (see StreamChatOpts.webDomains). */
  domains?: string[]
  /** Keep these hosts out of the provider's search results, never out of its fetch (StreamChatOpts.webSearchExcluded). */
  excludeHosts?: string[]
  /** Pages the provider's web search cited while this leg ran — the engine's word on what was read. */
  onCitations?: (citations: Citation[]) => void
  /** The searches the provider ran for this leg, where its API names them. */
  onSearches?: (searches: WebSearch[]) => void
  /** The tool this leg works for, as its requests are named in the app log (requestLog.ts). */
  logAs: string
  /** Ceiling on the provider's web lookups inside one request of this leg (Settings → AI → Limits). */
  webLookups?: number
  /** A smaller ceiling on the pages a request of this leg opens (StreamChatOpts.webFetchCap; Anthropic only). */
  webFetches?: number
  /** The caller's spend ceiling, apart from the signal: once it fires, no further request starts — no next round,
   *  no continuation of a paused reply, no retry (StreamChatOpts.budget) — and the running one ends on its own, so
   *  a reply whose cost arrives before its searches and pages (Anthropic) keeps them. */
  budget?: AbortSignal
  /** Told when the budget ran out after the leg had written something. That text is still returned and
   *  read like a finished answer, but the leg's time is spent: no further pass on the same budget. */
  onTimeout?: () => void
}

/**
 * Run one bounded research leg: web search only, no function tools — so it cannot call PrismLCA tools,
 * cannot mutate anything, and cannot recurse into itself. Returns the model's final text.
 *
 * Bounded in time as well as in rounds: past its budget the leg is abandoned and this throws, so the
 * caller can say what happened instead of returning an empty answer that looks like "nothing found".
 */
export async function runResearch(opts: ResearchOpts): Promise<string> {
  const budgetMs = opts.budgetMs ?? LEG_BUDGET_MS
  // Our own clock, kept separate from the caller's signal so "the user pressed Stop" and "this leg ran
  // out of time" stay distinguishable — they need different words in the answer.
  const clock = new AbortController()
  const timer = setTimeout(() => clock.abort(), budgetMs)
  const signal = opts.signal ? AbortSignal.any([opts.signal, clock.signal]) : clock.signal
  try {
    return await runLeg(opts, signal, clock)
  } finally {
    clearTimeout(timer)
  }
}

async function runLeg(opts: ResearchOpts, signal: AbortSignal, clock: AbortController): Promise<string> {
  // The leg is told its budget and told to write early. Both exist because of how a leg actually
  // dies: the partial text of an aborted stream IS kept and parsed (a truncated last line has no URL
  // and drops out), so a timeout only loses everything when the model saved its answer for a grand
  // finale — or spent the whole budget thinking. Naming the budget is what the big research products
  // do; it costs one line.
  const minutes = Math.max(1, Math.round((opts.budgetMs ?? LEG_BUDGET_MS) / 60_000))
  const messages: ChatMessage[] = [
    {
      role: 'system',
      content:
        `${opts.system}\n\n${WEB_TEXT_RULE_LEG}\n\nTime budget: about ${minutes} minute${minutes === 1 ? '' : 's'} of wall ` +
        'clock. Spend it searching and reading, not deliberating — and write your answer early: if ' +
        'time runs out, only what is already written survives.'
    },
    { role: 'user', content: opts.question }
  ]
  let text = ''
  const legModel = researchModelFor(opts.model)
  const reasoningEffort = legEffort(legModel)
  for (let round = 0; round < MAX_RESEARCH_ROUNDS; round++) {
    if (signal.aborted || opts.budget?.aborted) break
    let roundText = ''
    // No `tools` array beyond the provider's server-side web tools, which `webSearch` attaches
    // (OpenRouter and Anthropic: web search + page fetch; Google: google_search + url_context; OpenAI:
    // the Responses API web_search).
    roundText = await collectText({
      model: legModel,
      messages,
      webSearch: true,
      webDomains: opts.domains,
      webSearchExcluded: opts.excludeHosts,
      webLookupsCap: opts.webLookups,
      webFetchCap: opts.webFetches,
      onCitations: opts.onCitations,
      onSearches: opts.onSearches,
      reasoningEffort,
      signal,
      budget: opts.budget,
      // Well inside the leg's own clock, so a provider that refuses or a network that is gone ends the
      // leg with that error, not with "ran past its budget" from a clock that fired in a pause.
      retry: LEG_RETRY,
      onCost: opts.onCost,
      logAs: opts.logAs
    })
    text = roundText.trim()
    // Without function tools there is nothing to feed back — one pass is the whole leg.
    if (text) break
  }
  // Out of time, not out of answers. Said as an error rather than returned as "" so the caller can tell
  // the user which of the two happened; a silent empty leg reads as "the web knows nothing about this".
  if (clock.signal.aborted && !text)
    throw new ResearchTimeout(
      `The research ran past its ${Math.round((opts.budgetMs ?? LEG_BUDGET_MS) / 60_000)}-minute budget and was stopped. ` +
        'Ask again with a narrower question, or supply the figures yourself.'
    )
  // Out of time WITH an answer: the partial text is kept and returned, and the caller is told the clock
  // ended it — otherwise a leg cut off mid-answer looks like one that finished with time to spare.
  if (clock.signal.aborted) opts.onTimeout?.()
  return text
}

/**
 * The model a research leg runs on: the chosen one, or the active provider's research default when none is
 * chosen or the chosen row cannot search there (`webSearch: false` — Mistral's search takes only two of its
 * models). Resolved HERE, so the id the leg requests is the id its costs are booked under.
 */
export function researchModelFor(chosen: string | undefined): string {
  const provider = getActiveProvider()
  const fallback = providerDefaults(provider).research
  if (!chosen) return fallback
  if (modelBelongsTo(chosen, provider) && findModel(chosen, provider).webSearch === false) {
    aiWarn(`${chosen} cannot search the web under ${provider} — the research runs on ${fallback}`)
    return fallback
  }
  return chosen
}

/**
 * The reasoning effort a leg runs at on this model under the active provider: LOW unless the catalogue row
 * says otherwise (`researchEffort`). Low is the rule because a research leg's job is retrieval, and the
 * thinking dial is the budget that actually runs out — GLM 5.3 defaults to effort "max" (per OpenRouter's
 * model listing) and spent an entire eval leg reasoning without writing a line. The exceptions are rows
 * whose legs measurably stopped searching too early at low; why each one is set stands at the row.
 */
export function legEffort(model: string): ReasoningEffort {
  const provider = getActiveProvider()
  // Only the row this id names under this provider: findModel alone falls back to the provider's default
  // chat model, whose setting must not leak onto an id the catalogue does not know.
  return (modelBelongsTo(model, provider) && findModel(model, provider).researchEffort) || 'low'
}

/** A leg that ran past its wall-clock budget — the one failure the narrower retry is made for. */
export class ResearchTimeout extends Error {}

/**
 * Whether a failed leg is worth the one narrower retry. Not when the provider refused the key, the account
 * or the model: asking a smaller question fails the same way, and the retry only doubled the wait — with
 * expired keys, five legs reported "ran out of time" after 0 s and failed again.
 */
export function retryCanHelp(e: unknown): boolean {
  return !(e instanceof AiProviderError && ['auth', 'no_key', 'credits', 'no_endpoint'].includes(e.code))
}

/** What a failed leg's trace line says happened: out of time only when it was, else the error itself. */
export function legFailure(e: unknown): string {
  if (e instanceof ResearchTimeout) return 'ran out of time'
  const message = (e instanceof Error ? e.message : String(e)).trim().replace(/\.$/, '')
  return message.length > 90 ? `${message.slice(0, 87)}…` : message || 'the request failed'
}

/**
 * A bare host out of whatever the model or the caller wrote — "https://www.destatis.de/DE/x" and
 * "destatis.de" both become "destatis.de". Null for anything that is not a host.
 */
export function normalizeDomain(raw: string): string | null {
  const host = raw
    .trim()
    .toLowerCase()
    .replace(/^https?:\/\//, '')
    .replace(/^www\./, '')
    .replace(/[/?#].*$/, '')
    .replace(/[.,;:]+$/, '')
  return /^[a-z0-9-]+(\.[a-z0-9-]+)+$/.test(host) ? host : null
}

/** Normalise, de-duplicate and cap a domain list; the cap is OpenAI's documented ceiling. */
export function normalizeDomains(raw: unknown, cap = 20): string[] {
  if (!Array.isArray(raw)) return []
  const out: string[] = []
  for (const r of raw) {
    const d = typeof r === 'string' ? normalizeDomain(r) : null
    if (d && !out.includes(d)) out.push(d)
    if (out.length >= cap) break
  }
  return out
}

/** Pull the first JSON array/object out of a model answer (they like to wrap it in prose or fences). */
export function extractJson(text: string): unknown {
  const fenced = text.match(/```(?:json)?\s*([[{][\s\S]*?)```/)
  const candidate = fenced
    ? fenced[1]
    : text.slice(Math.min(...[text.indexOf('['), text.indexOf('{')].filter((i) => i >= 0).concat([0])))
  const start = candidate.search(/[[{]/)
  if (start < 0) throw new Error('no JSON found in the answer')
  // Walk to the matching bracket so trailing prose is ignored.
  const open = candidate[start]
  const close = open === '[' ? ']' : '}'
  let depth = 0
  let inString = false
  for (let i = start; i < candidate.length; i++) {
    const ch = candidate[i]
    // Brackets inside a string are text, not structure: a note like "]-shaped profile" ended the
    // array early and a valid answer was thrown away and re-asked.
    if (inString) {
      if (ch === '\\') i++
      else if (ch === '"') inString = false
      continue
    }
    if (ch === '"') inString = true
    else if (ch === open) depth++
    else if (ch === close) {
      depth--
      if (depth === 0) return JSON.parse(candidate.slice(start, i + 1))
    }
  }
  throw new Error('unterminated JSON in the answer')
}

// --- generic web research ---------------------------------------------------

const WEB_SYSTEM = `You research facts for life-cycle assessment practitioners.
Answer as a short list of findings. Rules:
- When the question or its context carries a URL, OPEN it and answer from that document. It was put
  there because somebody knows it holds the answer; a search result that merely resembles it is not a
  substitute. If the document does not contain what was asked, say so — do not quietly fall back.
- Search BROAD first, then narrow: short, general queries to see what the web holds, then refine
  toward the specific product, region and year. When results are thin, REPHRASE the question
  (synonyms, the other language, trade names) instead of narrowing a query that already found little.
- Write each finding down as soon as it is confirmed, one line at a time — never save the list for
  the end. A written finding survives a timeout; one still in your head does not.
- Every factual statement ends with its source as a bare URL in parentheses, e.g. "(https://…)".
- A statement you cannot source, you do not make. Say "not found" instead of estimating.
- Give numbers with units, and name the year or edition a figure refers to.
- Mark typical/industry-average values as such; prefer standards, EPDs, statistical offices,
  manufacturer data and peer-reviewed sources over blogs.
- After the URL, close every finding with a judgement tag in square brackets:
  [official|industry|media|community, high|medium|low: reason of a few words]. The first word is the
  best source's class — official (authority, statistical office, standard, EPD, peer review),
  industry (manufacturer, trade association), media (press, blogs, buying guides), community
  (forums, Q&A, reviews). The second is your confidence in the FINDING, and the reason must say why
  ("three independent sources give the same range", "single forum anecdote"). When unsure of the
  class, pick the LOWER one — an unclassifiable source is community, never official.
- When a finding answers the question itself (the figure that was asked for, not background or a
  neighbouring figure), put "direct" after the confidence: [media, low, direct: single buying guide].
- If every finding rests on media or community sources, add ONE last line naming where an official
  or manufacturer confirmation would live, as bare hosts: "authoritative_domains: destatis.de,
  example-manufacturer.com" (up to 5). Name only hosts you have reason to believe hold such a
  document; when you cannot name any, leave the line out — a guessed host narrows the next search
  to nothing. Omit the line when you already cite an official or industry source.
- No preamble, no closing summary — findings only.`

/** A single sourced finding. `sources` is empty only for lines the model failed to source. */
export interface WebFinding {
  text: string
  sources: string[]
  /** Best source's class, as judged by the research leg: official | industry | media | community. */
  source_class?: string
  /** The leg's confidence in the finding: high | medium | low. Words, not numbers, on purpose —
   *  a 1–5 scale reads as measured precision where there is only a judgement, and models cluster
   *  on 3–4; a word plus its reason is what the caller can actually weigh. */
  confidence?: string
  /** The few words behind the confidence ("three independent sources agree", "single forum post"). */
  confidence_note?: string
  /** The leg marked it as answering the question itself, not background. Orders the figure check, nothing else. */
  direct?: boolean
  /** What the figure check found, on the findings it took (webCheck.ts). */
  check?: FigureCheck
  /** True when at least one of `sources` is a page the search engine returned to the leg; false when
   *  none is — the leg opened them directly or wrote them from memory. Absent when the provider
   *  annotates nothing. */
  cited_by_search?: boolean
}

/** The hosts a leg names at the end of a media/community-only answer, pulled off the text. */
const AUTHORITATIVE_RE = /^\s*(?:[-*•]\s*)?authoritative[_ ]domains?\s*:\s*(.+?)\s*$/im

/**
 * Take the `authoritative_domains:` line out of a leg's answer. It carries no URL, so left in place
 * it would count as an unsourced statement and be dropped — silently losing the hosts the figure
 * check and the caller are pointed to. Returns the hosts (normalised) and the text without the line.
 */
export function splitAuthoritativeDomains(text: string): { domains: string[]; text: string } {
  const m = text.match(AUTHORITATIVE_RE)
  if (!m) return { domains: [], text }
  const domains = normalizeDomains(m[1].split(/[,;\s]+/), 5)
  return { domains, text: text.replace(m[0], '').trim() }
}

const URL_RE = /https?:\/\/[^\s)<>"']+/g

/** The judgement tag WEB_SYSTEM asks for: `[class, confidence(, direct): reason]` at the end of a finding. */
// Tolerant at the edges on purpose — the first evaluation run (z-ai/glm-5.3) wrote all 22 of
// its tags as full sentences: "[…, high: reason]." with a trailing period, and once "[official,
// high; reason]" with a semicolon before the reason. The strict version parsed none of them, so
// every finding came back "untagged", and an untagged finding is one the figure check takes for weak.
const TAG_RE =
  /\[\s*(official|industry|media|community)\s*[,;·|]\s*(high|medium|low)\s*(?:[,;·|]\s*(direct)\b\s*)?(?:[:;,]\s*([^\]]{1,200}))?\]\s*[.,;:!]*\s*$/i

/**
 * The "direct" mark where the leg put it. Asked for after the confidence, it also arrives as the reason's last
 * part — "[community, low: one blog; direct]", "[media, low: one table; direct for steel]" (Haiku 5.5 wrote it
 * there every time). The reason keeps its words unless the part is the bare mark: a reason that merely ends on
 * "…, direct measurement" may set the mark, which only orders the figure check, but loses nothing.
 */
function directMark(reason: string | undefined, marked: boolean): { note?: string; direct: boolean } {
  const note = reason?.trim()
  const late = note?.match(/(?:^|[;,])\s*direct\b([^;,]*)$/i)
  if (!late) return { note, direct: marked }
  return { note: late[1].trim() ? note : note!.slice(0, late.index).trim() || undefined, direct: true }
}

/**
 * Split the research answer into findings and pull the URLs out of each. Lines without a source are
 * dropped: the whole point of routing this through a sub-agent is that the parent gets a condensed
 * answer it can trust, and an unsourced claim in a condensed answer is indistinguishable from a
 * sourced one once the raw text is gone.
 */
export function parseFindings(
  text: string,
  sourcesRequired = true
): { findings: WebFinding[]; dropped: number } {
  const findings: WebFinding[] = []
  let dropped = 0
  for (const raw of text.split('\n')) {
    let line = raw.replace(/^\s*(?:[-*•]|\d+[.)])\s*/, '').trim()
    if (line.length < 12) continue
    // The judgement tag comes off the text and into fields — downstream readers (the provenance
    // log, a report chapter) want to weigh it, not to quote it. A missing tag is a missing tag:
    // the fields stay absent rather than being guessed here.
    const tag = line.match(TAG_RE)
    if (tag) line = line.slice(0, tag.index).trim()
    // Strip sentence punctuation BEFORE de-duplicating: "…/a." and "…/a" are the same source.
    const sources = [...new Set((line.match(URL_RE) ?? []).map((u) => u.replace(/[.,;)]+$/, '')))]
    if (!sources.length && sourcesRequired) {
      dropped++
      continue
    }
    const { note, direct } = directMark(tag?.[4], !!tag?.[3])
    findings.push({
      text: line,
      sources,
      ...(tag
        ? {
            source_class: tag[1].toLowerCase(),
            confidence: tag[2].toLowerCase(),
            ...(note ? { confidence_note: note } : {}),
            ...(direct ? { direct: true } : {})
          }
        : {})
    })
  }
  return { findings, dropped }
}

export interface WebResult {
  question: string
  findings: WebFinding[]
  sources: string[]
  /** How many statements were discarded for having no source. */
  unsourced_dropped: number
  /** Pages the search engine cited that the findings point to, with excerpts when the engine
   *  supplied them. The engine's record of what was read, not the model's. */
  evidence: Evidence[]
  /** What the titles and excerpts under `evidence` are, said where the caller reads them (webContent.ts). */
  evidence_note?: string
  /** Hosts the leg itself named as where an official/manufacturer confirmation would live. The
   *  figure check is pointed to them; the parent can hand them to a follow-up call as `domains`. */
  suggested_domains?: string[]
  /** The host allow list the leg ran under, when the caller set one. */
  domains?: string[]
  note?: string
  /** The figure check's record for the research log; the tool takes it off before the model reads the result. */
  web_check?: WebCheckRecord
}

/**
 * Research an arbitrary question on the web in an isolated context and return sourced findings.
 *
 * Same shape as the BOM researcher (a sub-agent is just a tool whose implementation is another
 * loop), but without its mass-balance anchor — so the only guard against a confident invention is
 * the source requirement, which is enforced here rather than merely requested in the prompt.
 */
export async function researchWeb(opts: {
  question: string
  /** What the parent conversation knows and the sub-agent cannot see (product, region, year, scope). */
  context?: string
  /** Allow unsourced statements through (default false). */
  allowUnsourced?: boolean
  model?: string
  signal?: AbortSignal
  onCost?: CostSink
  /**
   * One line about what this leg is doing, for the parent's trace — the same courtesy `researchBom`
   * has had all along. Without it a call that fans four questions out in parallel showed nothing but
   * a ticking clock. Measured: one `research_web` ran 285 seconds while the BOM call
   * beside it was naming each component as it landed. The information was equally available here.
   */
  onProgress?: (note: string) => void
  /** Which leg of a parallel fan this is, 1-based, and how many there are. */
  index?: number
  total?: number
  /** Ceiling on the provider's web lookups inside one request of this leg (Settings → AI → Limits). */
  webLookups?: number
  /** Restrict the leg's web search to these hosts (bare domains), for a caller that knows where the
   *  answer lives. Unset = open web; the leg may still name hosts, which the figure check is pointed to. */
  domains?: string[]
}): Promise<WebResult> {
  const question =
    opts.question.trim() +
    (opts.context?.trim() ? `\n\nContext you cannot see otherwise: ${opts.context.trim()}` : '')
  const domains = normalizeDomains(opts.domains)
  const book = new CitationBook()
  let suggested: string[] = []
  // Parallel legs share one progress line and each overwrites the last, so without this you see
  // whichever leg spoke most recently and never how many are still out. Measured: four
  // legs reporting into one row, no way to tell "one left" from "three left".
  const leg = opts.total && opts.total > 1 ? `[${opts.index ?? 1}/${opts.total}] ` : ''
  const sourcesRequired = !opts.allowUnsourced
  /** The question, shortened for a trace line — the full text can be a paragraph. */
  const label =
    opts.question.trim().length > 60
      ? `${opts.question.trim().slice(0, 57)}…`
      : opts.question.trim() || 'the question'
  let findings: WebFinding[] = []
  let dropped = 0
  opts.onProgress?.(`${leg}researching ${label}`)
  // Two retry shapes, mirrored from the BOM legs: an answer with nothing sourced gets one stricter
  // pass on the full budget, a leg that runs out of TIME gets one shorter, narrower attempt. The
  // web legs had only the first; a timed-out leg was simply lost, and the parent re-asked the same
  // question in a fresh call, paying the minutes twice (measured — the pattern the BOM
  // researcher was cured of).
  let timedOut = false
  let fullTries = 0
  for (;;) {
    const q = timedOut
      ? `${question}\n\nBE BRIEF: the three most decisive findings only, one line each, every line ` +
        'ending with its source URL and the [class, confidence] tag. Do not survey — the ' +
        'best-sourced figures are enough.'
      : fullTries === 0
        ? question
        : `${question}\n\nEvery statement MUST end with its source URL in parentheses. Statements without one are useless here.`
    let text = ''
    try {
      text = await runResearch({
        logAs: 'research_web',
        webLookups: opts.webLookups,
        question: q,
        system: WEB_SYSTEM,
        model: opts.model,
        signal: opts.signal,
        onCost: opts.onCost,
        budgetMs: timedOut ? RETRY_BUDGET_MS : undefined,
        domains: domains.length ? domains : undefined,
        onCitations: (c) => book.add(c),
        // Ran out of time with part of an answer: the budget is spent all the same, so what follows is
        // the short retry (when nothing usable came) and never the figure check.
        onTimeout: () => (timedOut = true)
      })
    } catch (e) {
      // Out of time or a dead connection — worth one narrow retry. A Stop from the user is not, and neither
      // is a refused key or account: the trace names the error and the leg fails at once.
      if (!timedOut && !opts.signal?.aborted && retryCanHelp(e)) {
        timedOut = true
        opts.onProgress?.(`${leg}${label}: ${legFailure(e)} — retrying with a narrower question`)
        continue
      }
      if (!opts.signal?.aborted) opts.onProgress?.(`${leg}${label}: ${legFailure(e)}`)
      throw e
    }
    if (text) {
      const split = splitAuthoritativeDomains(text)
      if (split.domains.length) suggested = split.domains
      const parsed = parseFindings(split.text, sourcesRequired)
      findings = parsed.findings
      dropped = parsed.dropped
      if (findings.length) break // another pass only makes sense when everything was unsourced
    }
    fullTries++
    if (fullTries >= 2) break
  }
  // One check of the weakly supported figures (webCheck.ts), bounded like every extra pass: not after a timeout
  // (that budget is spent), not when unsourced answers were allowed (nothing to hold a figure against), not after
  // a Stop, at most three figures, once, on its own short clock — a research fan quietly became half a run's bill
  // once, so free iteration is exactly what this must not be. A strong finding beside a weak one blocks nothing.
  const picks =
    findings.length && !timedOut && sourcesRequired && !opts.signal?.aborted ? checkCandidates(findings) : []
  const check = picks.length
    ? await checkFigures({
        question,
        findings,
        picks,
        book,
        // Under a caller's allow list a suggestion outside it cannot be searched; it is no hint then.
        suggested: domains.length ? [] : suggested,
        domains,
        opts,
        say: (note) => opts.onProgress?.(`${leg}${label}: ${note}`)
      })
    : undefined
  opts.onProgress?.(
    findings.length
      ? `${leg}${label}: ${findings.length} finding${findings.length === 1 ? '' : 's'}`
      : `${leg}${label}: nothing sourced`
  )
  // As for the BOM items: a provider's link becomes its page, and one that leads nowhere is no source.
  for (const f of findings)
    f.sources = f.sources.map((u) => book.canonical(u)).filter((u) => !(isProviderLink(u) && !book.has(u)))
  // The pages the check read on count among the call's sources, with their excerpts under `evidence`.
  const sources = [
    ...new Set(findings.flatMap((f) => [...f.sources, ...(f.check?.source ? [f.check.source] : [])]))
  ]
  // The engine's record against the model's (see BomItem.cited_by_search): marked, never dropped.
  if (book.size)
    for (const f of findings) if (f.sources.length) f.cited_by_search = f.sources.some((u) => book.has(u))
  const uncited = book.size ? findings.filter((f) => f.sources.length && !f.cited_by_search).length : 0
  const evidence = book.evidenceFor(sources)
  return {
    question: opts.question,
    findings,
    sources,
    unsourced_dropped: dropped,
    ...evidenceNote(evidence),
    evidence,
    ...(suggested.length ? { suggested_domains: suggested } : {}),
    ...(domains.length ? { domains } : {}),
    ...(check ? { web_check: check } : {}),
    note:
      [
        findings.length
          ? dropped
            ? `${dropped} statement(s) were discarded for having no source.`
            : ''
          : 'The research produced nothing with a usable source — ask the user, or narrow the question.',
        check ? checkNote(check) : '',
        uncited
          ? `${uncited} finding${uncited === 1 ? '' : 's'} cite${uncited === 1 ? 's' : ''} only URLs the search engine did not return (cited_by_search: false) — opened directly or written from memory; verify before relying on them.`
          : ''
      ]
        .filter(Boolean)
        .join(' ') || undefined
  }
}

/**
 * Run the figure check on the picked findings and put its verdict on each of them. Its time and money are its
 * own: a short clock, and a meter of its own beside the call's, so the log can say what the check cost. The
 * search leaves out the hosts of the weak findings, the fetch never does — a datasheet on such a host may still
 * be opened by its address. Under a caller's allow list nothing is left out (and Anthropic takes only one list).
 */
async function checkFigures(o: {
  question: string
  findings: WebFinding[]
  picks: number[]
  book: CitationBook
  suggested: string[]
  domains: string[]
  opts: { model?: string; signal?: AbortSignal; onCost?: CostSink; webLookups?: number }
  say: (note: string) => void
}): Promise<WebCheckRecord> {
  // A provider's link the book could not resolve is no page: it may lead to the very page being checked.
  const page = (u: string): string | null => {
    const p = o.book.canonical(u)
    return isProviderLink(p) ? null : p
  }
  const excluded = o.domains.length ? [] : excludedHosts(o.findings, o.picks, page)
  const tally = { usd: 0, requests: 0 }
  const started = Date.now()
  let outcome = 'done' as WebCheckRecord['outcome']
  let error: string | undefined
  let text = ''
  o.say(`checking ${o.picks.length} weakly supported figure${o.picks.length === 1 ? '' : 's'}`)
  try {
    text = await runResearch({
      logAs: 'research_web',
      // Its own ceiling on lookups, below the setting's: in a live run on Anthropic the check took as much as a
      // first leg, since every search's pages go back into the next request.
      webLookups: Math.min(o.opts.webLookups || CHECK_LOOKUPS, CHECK_LOOKUPS),
      question: checkQuestion(o.question, o.findings, o.picks, o.suggested),
      system: CHECK_SYSTEM,
      model: o.opts.model,
      signal: o.opts.signal,
      onCost: (m, u) => {
        tally.usd += u.cost ?? 0
        tally.requests += 1
        o.opts.onCost?.(m, u)
      },
      budgetMs: RETRY_BUDGET_MS,
      domains: o.domains.length ? o.domains : undefined,
      excludeHosts: excluded.length ? excluded : undefined,
      onCitations: (c) => o.book.add(c),
      onTimeout: () => (outcome = 'timeout')
    })
  } catch (e) {
    // The check is a bonus on a finished answer: its failure costs the answer nothing, and the figures it did
    // not reach say "not_checked".
    outcome = o.opts.signal?.aborted ? 'stopped' : e instanceof ResearchTimeout ? 'timeout' : 'failed'
    error = legFailure(e)
  }
  const checks = applyChecks(o.findings, o.picks, parseChecks(text), {
    page,
    key: urlKey,
    // As on the findings: absent when the provider annotates nothing.
    cited: (u) => (o.book.size ? o.book.has(u) : undefined)
  })
  o.picks.forEach((i, n) => (o.findings[i].check = checks[n]))
  const record: WebCheckRecord = {
    trigger: {
      findings: o.findings.length,
      weak: checkCandidates(o.findings, Infinity).length,
      direct: o.findings.filter((f) => f.direct).length
    },
    figures: o.picks.map((i, n) => ({
      finding: i + 1,
      text: statementOf(o.findings[i]).slice(0, 300),
      ...checks[n]
    })),
    ...(excluded.length ? { excluded_hosts: excluded } : {}),
    usd: Number(tally.usd.toFixed(4)),
    requests: tally.requests,
    ms: Date.now() - started,
    outcome,
    ...(error ? { error } : {})
  }
  const said = (['confirmed', 'differs', 'not_comparable', 'not_found', 'not_checked'] as const)
    .map((s) => [s, checks.filter((c) => c.status === s).length] as const)
    .filter(([, n]) => n)
    .map(([s, n]) => `${n} ${s.replace('_', ' ')}`)
  o.say(`check: ${said.join(', ')}${outcome === 'done' ? '' : ` (${outcome})`}`)
  return record
}

export { AiProviderError }
