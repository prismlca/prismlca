/**
 * The reference values' routes the main process calls (backend orchestration/reference_routes.py): what a family's
 * research is told, starting one, booking its requests and ending it, and — for the reviewer of a run's model — the
 * family's literature range with the model's result measured against it.
 */
import { call, type Transport } from './coreCalls'
import type { Asked } from './referencePrompt'
import type { JudgedStudy, LiteratureRange } from './referenceStudies'

const R = '/api/v1/orchestration'
const enc = encodeURIComponent

/** A family as its research would be told of it, or why it cannot be researched. */
export interface PlannedFamily {
  family: string
  asked: Asked
  why: string | null
}

/** What the reviewer of a run's model is given of its family's literature range. */
export interface TaskRange {
  family: string | null
  research_id?: string
  /** The range at the model's basis; null when the family has none that fits, or the result is in another
   *  indicator or at a basis the range lacks. */
  range: LiteratureRange | null
  ranges?: LiteratureRange[]
  paragraph?: string
  studies?: JudgedStudy[]
  built?: number | null
  basis?: string | null
  factor?: number | null
  other_sign?: boolean
  /** Outside the range: beyond its upper end (a range open below has only that one). */
  above?: boolean
}

export const references = {
  plan: (api: Transport, portfolioId: string, families?: string[], redo = false) => {
    const q = new URLSearchParams()
    for (const f of families ?? []) q.append('families', f)
    if (redo) q.set('redo', 'true')
    const qs = q.toString()
    return call<{ families: PlannedFamily[]; research_cap_usd: number }>(
      api,
      'GET',
      `${R}/portfolios/${enc(portfolioId)}/research-plan${qs ? `?${qs}` : ''}`
    )
  },
  start: (api: Transport, portfolioId: string, family: string, runId: string | null) =>
    call<{ id: string; family: string; version: number; asked: Asked }>(
      api,
      'POST',
      `${R}/portfolios/${enc(portfolioId)}/research`,
      { family, run_id: runId }
    ),
  book: (
    api: Transport,
    researchId: string,
    row: {
      request_id: string
      model: string
      cost_usd: number
      prompt: number
      cached: number
      completion: number
    }
  ) =>
    call<{ booked: boolean; spent_usd: number | null }>(
      api,
      'POST',
      `${R}/research/${enc(researchId)}/ledger`,
      row
    ),
  finish: (
    api: Transport,
    researchId: string,
    result: {
      outcome: 'found' | 'none' | 'failed'
      studies?: JudgedStudy[]
      ranges?: LiteratureRange[]
      paragraph?: string
      queries?: string[]
      note?: string
      model?: string
      /** What the research spent by its own count; the backend books what its bookings miss. */
      cost_usd: number
    }
  ) => call<Record<string, unknown>>(api, 'POST', `${R}/research/${enc(researchId)}/finish`, result),
  taskRange: (
    api: Transport,
    taskId: string,
    q: { method: string[]; score: number; amount?: number; unit?: string; resultUnit?: string }
  ) => {
    const p = new URLSearchParams({ method: JSON.stringify(q.method), score: String(q.score) })
    if (q.amount !== undefined) p.set('amount', String(q.amount))
    if (q.unit) p.set('unit', q.unit)
    if (q.resultUnit) p.set('result_unit', q.resultUnit)
    return call<TaskRange>(api, 'GET', `${R}/tasks/${enc(taskId)}/reference-range?${p.toString()}`)
  }
}
