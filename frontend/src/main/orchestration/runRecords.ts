/**
 * The records of a batch run, read and moved through the mode's own routes (backend
 * orchestration/run_routes.py): runs, tasks, attempts, the provisioning journal, bindings, assumptions and
 * decision needs. Every move names the lease the worker holds; a move that finds another lease or state
 * does nothing, and says so.
 */
import type { PilotChoice, RunShown } from '../../shared/orchestration'
import type { TaskStart } from './consistencyRecords'
import { call, type Transport } from './coreCalls'
import type { FamilyCheck } from './familyCheck'
import type { ShownEntry } from './knowledgeShown'
import type { ReviewSignals } from './reviewSignals'
import type { Revision } from './revisionBriefing'
import type { WorkOrderBrief } from './workOrderBriefing'

const enc = encodeURIComponent
const R = '/api/v1/orchestration'

export interface TaskRecord {
  id: string
  run_id: string
  product_id: string
  product_name: string | null
  state: string
  result: string | null
  attempts: number
  lease: number
  chat_id: string | null
  database: string | null
  binding_state: string | null
  cost_usd: number
  note: string | null
  /** Pilot (built first in its family) or follower; a task of an earlier build has none. */
  role?: 'pilot' | 'follower' | null
  family?: string | null
  plan?: { why?: string; start?: TaskStart } | null
  stale_reason?: string | null
  /** A work order's target: its plan carried out (`apply_plan`), by an AI worker (`agent`), or ended at once
   *  (`skip`); an outdated model given back to review without a run (`recompute`); a task that builds a model has
   *  none. */
  strategy?: 'apply_plan' | 'agent' | 'recompute' | 'skip' | null
  /** What a work order's target came to: changed, unchanged, skipped, needs_decision or failed; a model given
   *  back to review: returned, skipped or failed. */
  outcome?: string | null
}

export interface RunRecord {
  id: string
  portfolio_id: string
  title: string
  /** "build" for a run that builds models; else what its work order does. */
  kind?: string
  state: string
  settings: Record<string, unknown>
  spent_usd: number
  note: string | null
  pause_rule?: PauseRule | null
  /** Pilots first (the wave), then the series. */
  phase?: 'pilots' | 'series'
  /** What the run was started under, frozen with its profile revision. */
  limits?: { workers: number; budget_usd: number; cap_usd: number; follower_cap_usd?: number }
  /** The dearest request the portfolio's runs have booked, and how many they booked. */
  dearest_request_usd?: number
  ledger_requests?: number
  /** What of the profile and rules the run builds against changed since it started (backend basis.py). */
  moved_on?: string[]
  /** Whether the run looks for a literature range of its pilots' families before they start, and on which model
   *  ('' = the research default of the run's provider). */
  research?: { on: boolean; model: string }
  tasks: TaskRecord[]
}

/** Why a run waits (backend `runs.PAUSE_RULES`). */
export type PauseRule =
  | 'user'
  | 'budget'
  | 'family_red'
  | 'same_gate'
  | 'provider'
  | 'restart'
  | 'off'
  | 'error'
  | 'pilots'
  | 'decisions'

/** The run's records read for its rules: whether one says it should pause now. */
export interface RunHealth {
  pause: { rule: PauseRule; key: string; note: string } | null
}

/** One provider request of an attempt, booked as it is reported. */
export interface LedgerRow {
  request_id?: string
  leg: string
  model: string
  cost_usd: number
  prompt?: number
  cached?: number
  completion?: number
}

export interface PreviousAttempt {
  id: string
  n: number
  turn_id: string
  state: string
  outcome: string | null
  finish_status: string | null
  finish: Record<string, unknown> | null
  gate_report: GateReport | null
  answers: Array<{ id: string; question: string; answer: string | null }>
  /** The last attempt of an earlier run on the same model, for a task that continues it: it informs the
   *  briefing, and this task never settles it. */
  inherited?: boolean
  /** Decision needs the task took over from an earlier run's task, still waiting for a person. */
  open?: Array<{ id: string; question: string }>
}

/** The gates' verdict on an attempt: every gate's line, the first failure first. */
export interface GateReport {
  passed: boolean
  first: string | null
  gates: Array<{ gate: string; ok: boolean; detail: string }>
}

/** A delivered value of the product in doubt; `right_value` is a person's, with "wrong". */
export interface ProductDoubt {
  field: string
  delivered: string
  likely?: string
  state: 'suspected' | 'wrong' | 'right'
  right_value: string
}

export interface Briefing {
  run: { id: string; title: string; settings: Record<string, unknown>; portfolio_id?: string }
  task: { id: string; attempts: number; chat_id: string | null }
  product: {
    id: string
    key: string | null
    revision: string | null
    fields: Record<string, unknown>
    provenance: Record<string, unknown>
    /** What was said about delivered values that look wrong (backend product_doubts.of_task). */
    doubts?: ProductDoubt[]
    /** Whether a photo of it is saved (backend photos.py). */
    photo?: boolean
  }
  profile: { rev: number; body: Profile }
  rules: {
    rev: number
    rules: Array<{ id?: string; text?: string } | string>
    skills: Array<{ id: string; name: string; content: string }>
  }
  family: { key: string | null; path: string[] }
  knowledge: Array<Record<string, unknown>>
  /** Entries that may concern the product and found no room among those, by topic. */
  knowledge_more?: Array<{ id: string; topic: string }>
  previous_attempt: PreviousAttempt | null
  role?: 'pilot' | 'follower'
  /** How the model started (precedents.py); with the precedent's records when it has one. */
  start?: TaskStart | null
  /** The concerns about the model this one is a copy of (backend precedents.py `copied_concerns`); empty for a model
   *  built new, and for one that is maintained, revised or brought up to date. */
  copied_concerns?: string[]
  /** For an AI worker that changes an existing model: its work order (briefing.py `work_order_of`). */
  work_order?: WorkOrderBrief | null
  /** The settings that model was built under (backend model_past.py `built_under`); null for any other task. */
  built_under?: { profile: Profile; rules: Briefing['rules']['rules'] } | null
  /** Why the model this task takes up is outdated, when it is (briefing.py `_outdated`). */
  outdated?: string | null
  /** For a pilot a person sent back before its family's release (backend pilot_revision.py `briefed`). */
  revision?: Revision | null
  /** When its worker may say the product belongs to another family: what it compares the product with (backend
   *  family_report.py `check_of`); null when it may not. */
  family_check?: FamilyCheck | null
}

/** The processing profile as the backend validates it (orchestration/profile_format.py). */
export interface Profile {
  purpose?: string
  background?: { database?: string }
  methods?: string[][]
  method_family?: string
  functional_unit?: { primary?: string; secondary?: string }
  boundary?: string
  stages?: string[]
  electricity?: string
  transport_defaults?: { distribution_km?: number; mode?: string }
  country_of_sale?: string
  allowed_sources?: string[]
  web_research?: boolean
  roles?: Record<string, string>
  budget_usd?: number
  cost_cap_per_product_usd?: { pilot?: number; follower?: number }
  pilots_per_family?: number
  best_seller_by?: 'units' | 'revenue'
  pilot_release?: 'manual' | 'automatic'
  followers_start?: 'copy' | 'new'
  share_precedents?: boolean
  done?: { methods_computed?: string; health_errors?: number; review?: string }
}

export interface Assumption {
  id: string
  attempt_id: string
  target: AssumptionTarget
  statement: string
  body: Record<string, unknown>
  state: string
  /** Came with a copied model: its block carries the original's marker until it is adapted or dropped. */
  inherited_from?: string | null
  marker?: string
}

/** Whether an assumption still stands: not replaced by another (`adapted_as`), not dropped, and — one the
 *  copy came with — not yet settled. One that no longer stands has no block in the model, or one to go. */
export const isStanding = (a: Assumption): boolean =>
  !a.body?.adapted_as && !a.body?.dropped && (!a.inherited_from || a.state === 'pending')

export type AssumptionTarget =
  | { kind: 'exchange'; database: string; code: string; exchange: string }
  | { kind: 'process'; database: string; code: string }
  | { kind: 'parameter'; database: string; name: string }

export const runs = {
  create: (
    api: Transport,
    portfolioId: string,
    productIds: string[],
    pilots: PilotChoice[] = [],
    shown?: RunShown
  ) =>
    call<{ run: { id: string }; skipped: Array<{ product_id: string; reason: string }> }>(
      api,
      'POST',
      `${R}/portfolios/${enc(portfolioId)}/runs`,
      { product_ids: productIds, ...(pilots.length ? { pilots } : {}), ...(shown ? { shown } : {}) }
    ),
  list: (api: Transport, portfolioId: string) =>
    call<{ runs: Array<Record<string, unknown>>; dearest_request_usd: number; ledger_requests: number }>(
      api,
      'GET',
      `${R}/portfolios/${enc(portfolioId)}/runs`
    ),
  get: (api: Transport, runId: string) => call<RunRecord>(api, 'GET', `${R}/runs/${enc(runId)}`),
  setState: (
    api: Transport,
    runId: string,
    to: 'interrupted' | 'running' | 'cancelled',
    note?: string,
    rule?: PauseRule
  ) =>
    call<{ id: string; state: string }>(api, 'POST', `${R}/runs/${enc(runId)}/state`, {
      to,
      note: note?.slice(0, 500),
      ...(rule ? { rule } : {})
    }),
  health: (api: Transport, runId: string) => call<RunHealth>(api, 'GET', `${R}/runs/${enc(runId)}/health`),
  sweep: (api: Transport) => call<{ tasks: number; runs: number }>(api, 'POST', `${R}/runs/sweep`),
  next: async (api: Transport, runId: string) =>
    (await call<{ task: TaskRecord | null }>(api, 'POST', `${R}/runs/${enc(runId)}/next`)).task
}

export const tasks = {
  get: (api: Transport, taskId: string) =>
    call<TaskRecord & { decisions: Array<{ id: string; state: string }> }>(
      api,
      'GET',
      `${R}/tasks/${enc(taskId)}`
    ),
  move: async (
    api: Transport,
    task: Pick<TaskRecord, 'id' | 'lease'>,
    expect: string[],
    to: string,
    extra: { note?: string; result?: 'done' | 'deferred' } = {}
  ) =>
    (
      await call<{ moved: boolean }>(api, 'POST', `${R}/tasks/${enc(task.id)}/move`, {
        lease: task.lease,
        expect,
        to,
        ...extra
      })
    ).moved,
  takeOver: (api: Transport, taskId: string) =>
    call<TaskRecord>(api, 'POST', `${R}/tasks/${enc(taskId)}/take-over`),
  /** Back to its run's queue: a product that stopped before a worker began on it. */
  retry: (api: Transport, taskId: string) => call<TaskRecord>(api, 'POST', `${R}/tasks/${enc(taskId)}/retry`),
  briefing: (api: Transport, taskId: string) =>
    call<Briefing>(api, 'GET', `${R}/tasks/${enc(taskId)}/briefing`),
  /** The datasets opened by those who built the task's model before (backend model_past.py `opened`). */
  openedBefore: (api: Transport, taskId: string) =>
    call<{ datasets: Array<{ database: string; code: string }>; whole: boolean }>(
      api,
      'GET',
      `${R}/tasks/${enc(taskId)}/opened`
    ),
  knowledge: async (api: Transport, taskId: string, query?: string, family?: string) => {
    const q = new URLSearchParams()
    if (query) q.set('query', query)
    if (family) q.set('family', family)
    const qs = q.toString()
    return (
      await call<{ entries: Array<Record<string, unknown>> }>(
        api,
        'GET',
        `${R}/tasks/${enc(taskId)}/knowledge${qs ? `?${qs}` : ''}`
      )
    ).entries
  },
  /** The entries in force that this task's own worker wrote, at their current versions. */
  writtenKnowledge: async (api: Transport, taskId: string) =>
    (
      await call<{ entries: Array<Record<string, unknown>> }>(
        api,
        'GET',
        `${R}/tasks/${enc(taskId)}/written-knowledge`
      )
    ).entries,
  /** The objections of its reviews that stand for this attempt's task, in place of those recorded before. */
  recordObjections: (api: Transport, attemptId: string, objections: unknown[]) =>
    call<{ recorded: number }>(api, 'POST', `${R}/attempts/${enc(attemptId)}/entry-objections`, {
      objections
    }),
  startAttempt: (api: Transport, task: Pick<TaskRecord, 'id' | 'lease'>, turnId: string, chatId: string) =>
    call<{ id: string; n: number; turn_id: string }>(api, 'POST', `${R}/tasks/${enc(task.id)}/attempts`, {
      lease: task.lease,
      turn_id: turnId,
      chat_id: chatId
    }),
  afterTurn: (api: Transport, task: Pick<TaskRecord, 'id' | 'lease'>, attemptId: string) =>
    call<{ state: string; moved: boolean }>(api, 'POST', `${R}/tasks/${enc(task.id)}/after-turn`, {
      lease: task.lease,
      attempt_id: attemptId
    }),
  gateFailed: (
    api: Transport,
    task: Pick<TaskRecord, 'id' | 'lease'>,
    attemptId: string,
    report: GateReport
  ) =>
    call<{ state: string | null; moved: boolean }>(api, 'POST', `${R}/tasks/${enc(task.id)}/gate-failed`, {
      lease: task.lease,
      attempt_id: attemptId,
      report
    }),
  publish: (
    api: Transport,
    task: Pick<TaskRecord, 'id' | 'lease'>,
    attemptId: string,
    report: GateReport,
    signals?: ReviewSignals,
    shown: ShownEntry[] = []
  ) =>
    call<{ binding_state: string; changed: string[]; fingerprint?: string }>(
      api,
      'POST',
      `${R}/tasks/${enc(task.id)}/publish`,
      { lease: task.lease, attempt_id: attemptId, report, signals, shown }
    ),
  planOperation: (api: Transport, taskId: string, target: Record<string, unknown>) =>
    call<{ id: string; target: Record<string, unknown>; state: string; resumed: boolean }>(
      api,
      'POST',
      `${R}/tasks/${enc(taskId)}/operations`,
      { kind: 'provision', target }
    ),
  closeOperation: (api: Transport, opId: string, state: 'done' | 'conflict', note?: string) =>
    call<{ closed: boolean }>(api, 'POST', `${R}/operations/${enc(opId)}/close`, { state, note }),
  bind: (api: Transport, task: Pick<TaskRecord, 'id' | 'lease'>, database: string, birth: string) =>
    call<{ id: string; created: boolean }>(api, 'POST', `${R}/tasks/${enc(task.id)}/bind`, {
      lease: task.lease,
      database,
      birth
    }),
  binding: async (api: Transport, taskId: string) =>
    (
      await call<{
        binding: { database: string; birth: string; state: string; cloned_from?: string | null } | null
      }>(api, 'GET', `${R}/tasks/${enc(taskId)}/binding`)
    ).binding,
  assumptions: async (api: Transport, taskId: string) =>
    (await call<{ assumptions: Assumption[] }>(api, 'GET', `${R}/tasks/${enc(taskId)}/assumptions`))
      .assumptions
}

export const attempts = {
  end: (api: Transport, attemptId: string, outcome: string, costUsd: number) =>
    call<{ ended: boolean; finish_status: string | null }>(
      api,
      'POST',
      `${R}/attempts/${enc(attemptId)}/end`,
      {
        outcome,
        cost_usd: costUsd
      }
    ),
  book: (api: Transport, attemptId: string, row: LedgerRow) =>
    call<{ booked: boolean; spent_usd: number }>(api, 'POST', `${R}/attempts/${enc(attemptId)}/ledger`, row),
  finish: (api: Transport, attemptId: string, body: Record<string, unknown>) =>
    call<{ recorded: boolean; status: string; repeat?: boolean }>(
      api,
      'POST',
      `${R}/attempts/${enc(attemptId)}/finish`,
      body
    ),
  assume: (api: Transport, attemptId: string, body: Record<string, unknown>) =>
    call<{
      id: string
      state: string
      created: boolean
      adapts?: { marker: string; target: AssumptionTarget; statement: string }
      /** The range the record ended up with: the worker's, the knowledge entry's or the replaced one's. */
      range?: { low: number; high: number; range_basis?: string | null }
    }>(api, 'POST', `${R}/attempts/${enc(attemptId)}/assumptions`, body),
  rendered: (api: Transport, assumptionId: string) =>
    call<{ rendered: boolean }>(api, 'POST', `${R}/assumptions/${enc(assumptionId)}/rendered`),
  needDecision: (api: Transport, attemptId: string, body: Record<string, unknown>) =>
    call<{ id: string; created: boolean; group_id?: string }>(
      api,
      'POST',
      `${R}/attempts/${enc(attemptId)}/decisions`,
      body
    ),
  /** A delivered value that looks wrong (backend product_doubts.report): one doubt per value, however often. */
  doubt: (api: Transport, attemptId: string, body: { field: string; likely: string; reason: string }) =>
    call<ProductDoubt & { id: string }>(api, 'POST', `${R}/attempts/${enc(attemptId)}/doubts`, body),
  /** The product belongs to another family (backend family_report.report): with `check`, only whether it may,
   *  and the model to delete first; without, recorded once that model is gone, and the attempt ends waiting. */
  wrongFamily: (
    api: Transport,
    taskId: string,
    body: { attempt_id: string; family: string; reason: string; check?: boolean }
  ) =>
    call<{ database: string | null; family: string | null; already: boolean; id?: string }>(
      api,
      'POST',
      `${R}/tasks/${enc(taskId)}/wrong-family`,
      body
    )
}
