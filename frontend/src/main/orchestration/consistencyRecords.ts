/**
 * The records that keep a batch consistent across its products, through the mode's own routes (backend
 * orchestration/knowledge_routes.py): a worker's knowledge entries and claims, the pilot wave and its
 * release, and the precedents a follower starts from. A refusal of the knowledge base comes back as an
 * answer (`refused`, with the entries to read), never as an error: the worker acts on it.
 */
import type { ChoosableFamily, PilotChoice, PilotSummary, ReleaseDecision } from '../../shared/orchestration'
import { call, type Transport } from './coreCalls'
import type { Reading } from './knowledgeShown'
import type { AssumptionTarget, TaskRecord } from './runRecords'

const enc = encodeURIComponent
const R = '/api/v1/orchestration'

export interface KnowledgeEntry {
  id: string
  version: number
  topic: string
  statement: string
  scope: Record<string, string>
  key?: string | null
  value?: number | null
  unit?: string | null
  estimated?: boolean
  basis?: string
  /** Other products whose model uses it, of those it is for: "3 of 400 products" (knowledge_reach.py). */
  used_by?: string
}

export type Refused = { refused: string; code: string; entries: KnowledgeEntry[] }

/** A released model of the family a follower learns from, with what the orchestration knows of it. */
export interface Precedent {
  binding_id: string
  database: string
  product_id?: string
  product: string | null
  family: string
  state: string
  near_duplicate: boolean
  assumptions?: Array<{ marker: string; statement: string; value?: number; unit?: string; basis?: string }>
  knowledge?: Array<{ id: string; version: number; topic: string; current: boolean }>
  /** What its worker wanted the person deciding on it to know. */
  concerns?: string[]
}

/** How a task's model starts, decided once (backend precedents.start_of). */
export interface TaskStart {
  strategy: 'new' | 'copy'
  reason: string
  precedent?: Precedent
}

/** Where a copied model still says what its original says (backend copied_texts.py). */
export interface CopiedText {
  kind: 'process' | 'exchange' | 'parameter' | 'study'
  name: string
  /** The process an exchange stands in. */
  process?: string
  code?: string
  exchange?: string | null
  sentences: string[]
}

export const knowledge = {
  /** `reading`: what the model has read of the base (knowledgeShown.ts); a write waits until it has read its
   *  scope, a correction of another worker's entry the same. */
  write: (
    api: Transport,
    attemptId: string,
    entry: Record<string, unknown>,
    distinctFrom: string[],
    reading: Reading
  ) =>
    call<{ entry: KnowledgeEntry } | Refused>(api, 'POST', `${R}/attempts/${enc(attemptId)}/knowledge`, {
      entry,
      distinct_from: distinctFrom,
      ...reading
    }),
  replace: (
    api: Transport,
    attemptId: string,
    id: string,
    version: number,
    entry: Record<string, unknown>,
    reason: string,
    reading: Reading,
    /** In a work order: what shows the entry wrong for products the order does not cover (order_knowledge.py). */
    beyondOrder: string
  ) =>
    call<{ entry: KnowledgeEntry; affected: Array<{ database: string; state: string }> } | Refused>(
      api,
      'POST',
      `${R}/attempts/${enc(attemptId)}/knowledge/${enc(id)}/replace`,
      { version, entry, reason, beyond_order: beyondOrder, ...reading }
    ),
  apply: (api: Transport, attemptId: string, id: string, version: number, how: string) =>
    call<{ applied: { id: string; version: number } } | Refused>(
      api,
      'POST',
      `${R}/attempts/${enc(attemptId)}/knowledge/${enc(id)}/apply`,
      { version, how }
    ),
  claim: (api: Transport, attemptId: string, topic: string, scope?: Record<string, unknown>) =>
    call<Record<string, unknown>>(api, 'POST', `${R}/attempts/${enc(attemptId)}/claims`, {
      topic,
      ...(scope ? { scope } : {})
    }),
  /** An assumption of the model, inherited or its own, does not hold for this product: recorded, and its
   *  target named. */
  drop: (api: Transport, attemptId: string, marker: string, reason: string) =>
    call<{ dropped: { marker: string; target: AssumptionTarget; statement: string }; replaced_by?: string }>(
      api,
      'POST',
      `${R}/attempts/${enc(attemptId)}/assumptions/drop`,
      { marker, reason }
    )
}

export const pilots = {
  plan: (api: Transport, portfolioId: string, productIds: string[], chosen: PilotChoice[]) =>
    call<{
      pilots: Array<{ product_id: string; product: string | null; family: string | null; reason: string }>
      followers: number
      pilots_per_family: number
      pilot_release?: 'manual' | 'automatic'
      families?: ChoosableFamily[]
      max_pilots?: number
      left_out?: number
    }>(api, 'POST', `${R}/portfolios/${enc(portfolioId)}/runs/plan`, {
      product_ids: productIds,
      pilots: chosen
    }),
  summary: (api: Transport, runId: string) =>
    call<PilotSummary>(api, 'GET', `${R}/runs/${enc(runId)}/pilots`),
  release: (api: Transport, runId: string, decisions: ReleaseDecision[]) =>
    call<{ state: string; released: string[]; left_out: string[]; sent_back?: string[] }>(
      api,
      'POST',
      `${R}/runs/${enc(runId)}/release`,
      {
        decisions
      }
    )
}

export const precedents = {
  start: (api: Transport, taskId: string) => call<TaskStart>(api, 'POST', `${R}/tasks/${enc(taskId)}/start`),
  inherit: (
    api: Transport,
    task: Pick<TaskRecord, 'id' | 'lease'>,
    mapping: { processes: Record<string, string>; exchanges: Record<string, string> },
    markers: string[]
  ) =>
    call<{ assumptions: number; knowledge: number }>(api, 'POST', `${R}/tasks/${enc(task.id)}/inherit`, {
      lease: task.lease,
      mapping,
      markers
    }),
  /** The copied model is discarded, to be built anew (backend precedents.discard_copy): with `check`, only whether
   * it may, before the model is emptied; without, the record after. Recorded once, it answers `already`. */
  discard: (api: Transport, taskId: string, attemptId: string, reason: string, check = false) =>
    call<{
      database: string
      precedent?: Precedent
      assumptions: number
      knowledge: number
      already: boolean
    }>(api, 'POST', `${R}/tasks/${enc(taskId)}/discard-copy`, { attempt_id: attemptId, reason, check }),
  copiedTexts: (api: Transport, taskId: string) =>
    call<{ original: string | null; texts: CopiedText[] }>(
      api,
      'GET',
      `${R}/tasks/${enc(taskId)}/copied-texts`
    ),
  list: async (api: Transport, taskId: string, query?: string) =>
    (
      await call<{ precedents: Precedent[] }>(
        api,
        'GET',
        `${R}/tasks/${enc(taskId)}/precedents${query ? `?query=${enc(query)}` : ''}`
      )
    ).precedents
}
