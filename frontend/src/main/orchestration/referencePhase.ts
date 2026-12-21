/**
 * A run's first phase when its profile asks for it: the literature range of each family its pilots build, researched
 * before the pilots start (referenceResearch.ts) — only for families without a range that fits the profile, at most
 * two at a time, each holding back its ceiling in the run's budget like a product does (costs.ts). A family the budget
 * no longer holds is left without; a family that cannot be researched (no indicator ticked, a name that is only a
 * brand, no quantity) is left without and said why. The pilots start when the phase is over, whatever it found:
 * nothing here holds a model back.
 */
import { getSettings } from '../settings'
import type { CostSample } from '../ai/stream'
import type { Transport } from './coreCalls'
import type { BudgetBook } from './costs'
import { references } from './referenceRecords'
import { researchFamily, type ResearchOutcome } from './referenceResearch'
import type { RunRecord } from './runRecords'

/** Families researched at a time: two keep the phase short without crowding the run's provider. */
export const RESEARCH_AT_ONCE = 2

export interface PhaseEnv {
  api: Transport
  run: RunRecord
  book: BudgetBook
  signal: AbortSignal
  /** Whether the run still starts new work (not paused, stopped or cancelled). */
  taking: () => boolean
  monthly: (modelId: string, u: CostSample) => void
  /** The run's budget is spent: stop everything. */
  over: () => void
  /** The families being researched now, for the board. */
  onChange: (researching: string[]) => void
}

/** The families of the run's pilots still to be built, in the run's order. */
export function pilotFamilies(run: RunRecord): string[] {
  const out: string[] = []
  for (const t of run.tasks)
    if (
      (t.role ?? 'pilot') === 'pilot' &&
      t.family &&
      ['queued', 'interrupted'].includes(t.state) &&
      !out.includes(t.family)
    )
      out.push(t.family)
  return out
}

/** Whether the run researches first: its profile says so, it has pilots to build, and web search is on. */
export function researchesFirst(run: RunRecord): boolean {
  return run.research?.on === true && run.phase === 'pilots' && getSettings().webSearchEnabled === true
}

export async function researchPhase(env: PhaseEnv): Promise<ResearchOutcome[]> {
  if (!researchesFirst(env.run)) return []
  const families = pilotFamilies(env.run)
  if (!families.length) return []
  // What one research may spend at most comes with the plan (backend references.py RESEARCH_CAP_USD).
  const { families: planned, research_cap_usd: cap } = await references.plan(
    env.api,
    env.run.portfolio_id,
    families
  )
  const queue = planned.filter((f) => !f.why).map((f) => f.family)
  const out: ResearchOutcome[] = []
  const now = new Set<string>()
  let full = false
  const next = async (): Promise<void> => {
    // Web search switched off meanwhile ends the phase: no family more is researched (referenceResearch.ts checks too).
    while (queue.length && env.taking() && getSettings().webSearchEnabled && !env.signal.aborted && !full) {
      const family = queue[0]
      const key = `research:${family}`
      const admitted = env.book.admit(key, cap)
      if (admitted === 'full') {
        full = true
        return
      }
      // Another research holds what is left: this lane ends, the other one goes on with the queue.
      if (admitted === 'wait') return
      queue.shift()
      now.add(family)
      env.onChange([...now])
      let total = 0
      try {
        const done = await researchFamily({
          api: env.api,
          portfolioId: env.run.portfolio_id,
          family,
          runId: env.run.id,
          model: env.run.research?.model ?? '',
          capUsd: cap,
          signal: env.signal,
          monthly: env.monthly,
          onBooked: (cost, spentNow) => {
            total += cost
            env.book.booked(key, cost, spentNow)
            if (env.book.over()) env.over()
          }
        })
        out.push(done)
      } catch (e) {
        // The research could not even begin (the backend refused it): the family is left without.
        out.push({
          family,
          outcome: 'failed',
          counted: 0,
          costUsd: total,
          note: e instanceof Error ? e.message : String(e)
        })
      } finally {
        env.book.release(key, total)
        now.delete(family)
        env.onChange([...now])
      }
    }
  }
  await Promise.all(Array.from({ length: RESEARCH_AT_ONCE }, () => next()))
  return out
}
