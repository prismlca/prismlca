/**
 * Sorting the knowledge entries that workers wrote by the families they concern: what is open is read from the
 * backend (knowledge_families.py), asked question by question, and every answer kept as it comes, so a pass that
 * stops half way keeps what it was paid for. An entry no answer came for stays open, and open means it may concern
 * every family: nothing a model does or fails to do here hides an entry by itself.
 *
 * A batch run sorts beside its workers (`RunSorter`); outside a run a person starts it (knowledgeSortingIpc.ts).
 */
import { randomUUID } from 'node:crypto'

import type { CostSample } from '../ai/stream'
import { runWithProvider } from '../ai/providers/state'
import type { ProviderId } from '../ai/providers/types'
import { getSettings } from '../settings'
import { allowedSources } from './briefing'
import { classifyModel } from './classifyModel'
import { call, type Transport } from './coreCalls'
import type { BudgetBook } from './costs'
import { askSort, type SortEntry, type SortFamily, type SortQuestion } from './knowledgeSortingPrompt'
import type { Profile, RunRecord } from './runRecords'

/** Families one question about an entry lists at most: the backend takes a bounded list, and so does attention. */
const PER_QUESTION = 200
/** A booking is tried this often: its request id makes a repeated one count once. */
const BOOKING_TRIES = 3
/** Questions in flight at once: they are independent, and more would let the spend run further past its limit. */
const AT_ONCE = 3

let outside: AbortController | null = null

/** Whether a person has entries sorted outside a run (knowledgeSortingIpc.ts): a run does not start beside it, for its
 *  hold on the workspace would refuse the answers and the bookings of requests already paid for. */
export const sortingOutside = (): boolean => outside !== null
export const holdSorting = (controller: AbortController | null): void => {
  outside = controller
}
export const stopSortingOutside = (): void => outside?.abort()

const base = (portfolioId: string): string =>
  `/api/v1/orchestration/portfolios/${encodeURIComponent(portfolioId)}`

interface Pending {
  entries: string[]
  families: SortFamily[]
  questions: Array<{ family: string; entries: string[] }>
  texts: Record<string, SortEntry>
}

/** The questions that are open now. */
export async function openQuestions(api: Transport, portfolioId: string): Promise<SortQuestion[]> {
  const p = await call<Pending>(api, 'GET', `${base(portfolioId)}/knowledge-sorting`)
  const families = new Map(p.families.map((f) => [f.name, f]))
  return [
    ...p.entries.flatMap((id): SortQuestion[] => {
      const entry = p.texts[id]
      const others = p.families.filter((f) => f.name !== entry.home)
      return Array.from({ length: Math.ceil(others.length / PER_QUESTION) }, (_, i) => ({
        kind: 'entry',
        entry,
        families: others.slice(i * PER_QUESTION, (i + 1) * PER_QUESTION)
      }))
    }),
    ...p.questions.flatMap((q): SortQuestion[] => {
      const family = families.get(q.family)
      return family ? [{ kind: 'family', family, entries: q.entries.map((id) => p.texts[id]) }] : []
    })
  ]
}

const keyOf = (q: SortQuestion): string =>
  q.kind === 'entry'
    ? `${q.entry.id}@${q.entry.version}:${q.families[0]?.name}`
    : `${q.family.name}@${q.family.state}:${q.entries.map((e) => `${e.id}@${e.version}`).join()}`

export interface SortEnv {
  api: Transport
  portfolioId: string
  /** The run it belongs to: its spend counts there. */
  runId?: string
  model: string
  signal: AbortSignal
  /** Aborted once the spend has reached its limit. */
  budget: AbortSignal
  /** Whether another question may go out. */
  taking: () => boolean
  onCost: (model: string, sample: CostSample) => void
  /** A request was reported at this cost. */
  onSpent: (costUsd: number) => void
  /** It is booked; the run's spend as the backend has it now. */
  onBooked: (spentNow: number | null) => void
  onProgress?: (done: number, total: number) => void
}

async function book(env: SortEnv, row: Record<string, unknown>): Promise<number | null> {
  for (let tried = 1; ; tried += 1)
    try {
      const path = `${base(env.portfolioId)}/knowledge-sorting/ledger`
      return (await call<{ spent_usd: number | null }>(env.api, 'POST', path, row)).spent_usd
    } catch (e) {
      if (tried >= BOOKING_TRIES) throw e
    }
}

/** Ask `questions` and record the answers. Resolves with how many got one; throws what stopped it (a provider error,
 *  a refused booking), once the questions in flight have ended. `unread` collects those whose reply was no answer. */
export async function sortEntries(
  questions: SortQuestion[],
  env: SortEnv,
  unread: Set<string>
): Promise<number> {
  const queue = [...questions]
  const booked: Promise<unknown>[] = []
  let done = 0
  let failure: unknown
  const fail = (e: unknown): void => {
    failure ??= e
  }
  const onCost = (model: string, s: CostSample): void => {
    env.onCost(model, s)
    const cost = Number(s.cost) || 0
    // Counted as it is reported, whether or not the booking arrives: the budget is held against what was spent.
    env.onSpent(cost)
    const row = {
      run_id: env.runId ?? null,
      request_id: s.requestId || `sort-${randomUUID()}`,
      model,
      cost_usd: cost,
      prompt: s.prompt,
      cached: s.cached,
      completion: s.completion
    }
    booked.push(book(env, row).then(env.onBooked, fail))
  }
  const lane = async (): Promise<void> => {
    while (
      queue.length &&
      failure === undefined &&
      env.taking() &&
      !env.signal.aborted &&
      !env.budget.aborted
    ) {
      const q = queue.shift()!
      try {
        const answers = await askSort(q, {
          model: env.model,
          signal: env.signal,
          budget: env.budget,
          maxTokens: getSettings().maxTokens,
          onCost
        })
        if (answers) {
          const states = Object.fromEntries(
            (q.kind === 'entry' ? q.families : [q.family]).map((f) => [f.name, f.state])
          )
          await call(env.api, 'POST', `${base(env.portfolioId)}/knowledge-sorting`, {
            model: env.model,
            states,
            answers
          })
          done += 1
          env.onProgress?.(done, questions.length)
        } else if (!env.signal.aborted && !env.budget.aborted) unread.add(keyOf(q))
      } catch (e) {
        if (!env.signal.aborted && !env.budget.aborted) fail(e)
      }
    }
  }
  env.onProgress?.(0, questions.length)
  await Promise.all(Array.from({ length: AT_ONCE }, lane))
  await Promise.all(booked)
  if (failure !== undefined) throw failure
  return done
}

/** What a run gives its sorter. */
export interface RunSortEnv {
  api: Transport
  runId: string
  provider: ProviderId
  book: BudgetBook
  /** Stop now. */
  signal: AbortSignal
  /** Whether the run still starts new work (not paused, stopped or cancelled). */
  taking: () => boolean
  monthly: (modelId: string, u: CostSample) => void
  /** The run's budget is spent: stop everything. */
  over: () => void
  /** How many questions are open now, for the board. */
  onChange: (open: number) => void
}

/**
 * The sorting beside a run's workers: what is open when it starts, and each entry as soon as a worker has written or
 * corrected it. One pass at a time. Its failure is never the run's: the entries stay open, and the next write tries
 * again; a question whose reply could not be read is not put again in this run.
 */
export class RunSorter {
  private working: Promise<void> | null = null
  private again = false
  private readonly unread = new Set<string>()
  private setup: { portfolioId: string; model: string } | null = null

  constructor(private readonly env: RunSortEnv) {}

  /** The run starts: sort what is open, if it builds models and its profile lets workers use the knowledge base. */
  start(): void {
    this.look(true)
  }

  /** An entry was written or corrected. */
  wrote(): void {
    this.look(false)
  }

  /** Resolves when nothing is being sorted: before the run's first product, and before it ends. */
  async settled(): Promise<void> {
    while (this.working) await this.working
  }

  private look(starting: boolean): void {
    if (this.working) {
      this.again = true
      return
    }
    this.working = this.work(starting)
      .catch(() => undefined)
      .then(() => {
        this.working = null
        this.env.onChange(0)
        const again = this.again
        this.again = false
        if (again && this.env.taking()) this.look(false)
      })
  }

  private async work(starting: boolean): Promise<void> {
    const { env } = this
    if (!env.taking()) return
    await runWithProvider(env.provider, async () => {
      if (!this.setup) {
        const run = await call<RunRecord>(
          env.api,
          'GET',
          `/api/v1/orchestration/runs/${encodeURIComponent(env.runId)}`
        )
        const profile = await call<{ body?: Profile }>(env.api, 'GET', `${base(run.portfolio_id)}/profile`)
        // A run that only carries out plans or calculates again asks no model anything, unless its workers write.
        if (
          starting &&
          (run.kind !== 'build' || !allowedSources(profile.body ?? {}).includes('knowledge base'))
        )
          return
        this.setup = {
          portfolioId: run.portfolio_id,
          model: await classifyModel(env.api, run.portfolio_id)
        }
      }
      const { portfolioId, model } = this.setup
      const questions = (await openQuestions(env.api, portfolioId)).filter((q) => !this.unread.has(keyOf(q)))
      if (!questions.length) return
      const budget = new AbortController()
      if (env.book.over()) return
      await sortEntries(
        questions,
        {
          api: env.api,
          portfolioId,
          runId: env.runId,
          model,
          signal: env.signal,
          budget: budget.signal,
          taking: env.taking,
          onCost: env.monthly,
          onBooked: (spentNow) => env.book.booked('sorting', 0, spentNow),
          onSpent: (cost) => {
            env.book.booked('sorting', cost, null)
            if (env.book.over()) {
              budget.abort()
              env.over()
            }
          },
          onProgress: (done, total) => env.onChange(total - done)
        },
        this.unread
      )
    })
  }
}
