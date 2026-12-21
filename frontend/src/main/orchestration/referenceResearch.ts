/**
 * One family's literature range researched: an agent with the provider's web search only (ai/subagent.ts
 * `runResearch` — no PrismLCA tool, nothing it could change) is told the family as the backend describes it, without
 * brands or product names, and answers with the studies it found. The program judges them (referenceStudies.ts),
 * converts them and builds the range; the backend keeps it as the family's new version (references.py).
 *
 * Every request is booked as the provider reports it: into the research's own ledger and, in a run, into the run's
 * spend — and through ``onCost`` into the run's budget book, so the run holds its budget against it like against a
 * worker. A research stops once it has spent its cap (backend references.py RESEARCH_CAP_USD) and searches the web as
 * often as Settings → AI allows a research; a request already under way ends first, so it may pass the cap by that
 * request, and its answer is kept. A research that fails leaves the family's earlier range as it was.
 */
import { randomUUID } from 'node:crypto'
import { CitationBook } from '../ai/citationBook'
import type { CostSample } from '../ai/stream'
import { modelForActive } from '../ipc/shared'
import { getSettings } from '../settings'
import { extractJson, legFailure, researchModelFor, runResearch } from '../ai/subagent'
import type { Transport } from './coreCalls'
import { RESEARCH_SYSTEM, researchQuestion } from './referencePrompt'
import { references } from './referenceRecords'
import { judgeAnswer } from './referenceStudies'

/** The searches a research's end records at most (backend reference_routes.py FinishBody). */
const MAX_QUERIES = 50

/** Researches begun outside a run (the Results tab) that still work. A run does not start while one does: once it
 *  held the workspace, the research's bookings and its result would be refused. */
let outside = 0
export const researchingOutside = (): boolean => outside > 0
export async function outsideRun<T>(work: () => Promise<T>): Promise<T> {
  outside++
  try {
    return await work()
  } finally {
    outside--
  }
}

/** Wall-clock ceiling of one family's research: a survey of several studies, not one figure. */
const RESEARCH_BUDGET_MS = 8 * 60_000
/** The pages one research opens at most (with Anthropic). Its searches keep the settings' lookup cap; the pages are
 *  where the cost is: a study or EPD is mostly a PDF, read whole — each page as an image and its text, past any
 *  text limit — and again by every later step of the request, so a handful of opened EPDs takes one research past a
 *  million tokens. The figures of a study need its page, so a few stay. */
const RESEARCH_FETCHES = 3

export interface ResearchOutcome {
  family: string
  outcome: 'found' | 'none' | 'failed'
  /** Counted studies at the family's bases, and what the research cost. */
  counted: number
  costUsd: number
  note?: string
}

export async function researchFamily(o: {
  api: Transport
  portfolioId: string
  family: string
  runId: string | null
  /** The research model chosen in the profile, as stored; resolved under the active provider (one chosen under
   *  another provider, or none, runs on the provider's research default). */
  model: string
  /** What the research may spend: it stops once it has. */
  capUsd: number
  signal?: AbortSignal
  /** Each request's cost as it is booked (null: the booking failed); for the run's budget book. */
  onBooked?: (cost: number, spentNow: number | null) => void
  /** The month's usage ledger (ai/usage.ts). */
  monthly?: (modelId: string, u: CostSample) => void
}): Promise<ResearchOutcome> {
  // Checked again right before the first request: the switch may have been turned off since the research was asked.
  if (!getSettings().webSearchEnabled)
    return {
      family: o.family,
      outcome: 'failed',
      counted: 0,
      costUsd: 0,
      note: 'Web search is off in Settings.'
    }
  let started: Awaited<ReturnType<typeof references.start>>
  try {
    started = await references.start(o.api, o.portfolioId, o.family, o.runId)
  } catch (e) {
    // Refused before anything was sent: the family is described no more, or a research of it runs already.
    return { family: o.family, outcome: 'failed', counted: 0, costUsd: 0, note: legFailure(e) }
  }
  // Past the cap no further request starts; the one that crossed it runs to its end. Its cost arrives before its
  // searches and pages, and cutting it there would keep the paid answer but lose what proves its sources.
  const cap = new AbortController()
  const capped = (): boolean => cap.signal.aborted
  const book = new CitationBook()
  const cited: string[] = []
  const queries: string[] = []
  let cost = 0
  const pending = new Set<Promise<void>>()
  const model = researchModelFor(modelForActive(o.model) || undefined)
  const onCost = (modelId: string, u: CostSample): void => {
    o.monthly?.(modelId, u)
    const c = Number.isFinite(u.cost) ? Math.max(0, u.cost as number) : 0
    cost += c
    if (o.capUsd > 0 && cost >= o.capUsd) cap.abort()
    const p: Promise<void> = references
      .book(o.api, started.id, {
        request_id: u.requestId ?? `local-${randomUUID()}`,
        model: modelId,
        cost_usd: c,
        prompt: u.prompt ?? 0,
        cached: u.cached ?? 0,
        completion: u.completion ?? 0
      })
      .then(
        (r) => o.onBooked?.(c, r.spent_usd),
        () => o.onBooked?.(c, null)
      )
      .finally(() => pending.delete(p))
    pending.add(p)
  }
  let finished: ResearchOutcome
  try {
    const text = await runResearch({
      question: researchQuestion(started.asked),
      system: RESEARCH_SYSTEM,
      model,
      signal: o.signal,
      budget: cap.signal,
      budgetMs: RESEARCH_BUDGET_MS,
      webLookups: getSettings().researchWebLookups,
      webFetches: RESEARCH_FETCHES,
      onCost,
      onCitations: (c) => {
        book.add(c)
        for (const x of c) cited.push(x.url, ...(x.via ?? []))
      },
      onSearches: (s) => {
        // The first distinct ones, as many as the research's end takes (backend FinishBody).
        for (const x of s)
          if (x.query && queries.length < MAX_QUERIES && !queries.includes(x.query)) queries.push(x.query)
      },
      logAs: 'reference_research'
    })
    // An answer that came back is judged even when its request took the research past its cap: it is paid for.
    const judged = judgeAnswer(extractJson(text), started.asked.bases, started.asked.unit, book, cited)
    const counted = judged.studies.filter((s) => s.counted).length
    const outcome = judged.ranges.length ? 'found' : 'none'
    await Promise.all([...pending])
    await references.finish(o.api, started.id, {
      outcome,
      studies: judged.studies,
      ranges: judged.ranges,
      paragraph: judged.paragraph,
      queries,
      note: outcome === 'none' ? judged.none || 'No study counted.' : undefined,
      model,
      cost_usd: cost
    })
    finished = { family: o.family, outcome, counted, costUsd: cost }
  } catch (e) {
    const note = capped()
      ? `Stopped once it had spent its cap of $${o.capUsd.toFixed(2)}.`
      : o.signal?.aborted
        ? 'Stopped.'
        : legFailure(e)
    await Promise.all([...pending])
    await references
      .finish(o.api, started.id, { outcome: 'failed', note, queries, model, cost_usd: cost })
      .catch(() => undefined)
    finished = { family: o.family, outcome: 'failed', counted: 0, costUsd: cost, note }
  }
  return finished
}
