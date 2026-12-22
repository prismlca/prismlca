/**
 * Batch runs as the orchestration page reads them: the run records from the backend, and the words the
 * page uses for their states. Starting, pausing, stopping, resuming and taking over go through the main
 * process (`window.prism.orchestration`), because the run itself works there; so does what the working run
 * holds now (`liveRun`), which its records cannot say yet.
 */
import type { WorkerStep } from '../../../../shared/orchestration'
import { api } from '../../lib/api'
import type { Outcome } from './workOrderApi'

export type RunState = 'running' | 'interrupted' | 'done' | 'cancelled'

/** Why a paused run waits (backend `runs.PAUSE_RULES`). */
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

export interface RunSummary {
  id: string
  title: string
  state: RunState
  pause_rule?: PauseRule | null
  note?: string | null
  spent_usd: number
  tasks: number
  finished: number
  created_at: string
  updated_at: string
}

export interface RunTask {
  id: string
  product_id: string
  product_name: string | null
  state: string
  result: 'done' | 'deferred' | null
  attempts: number
  chat_id?: string | null
  database: string | null
  binding_state: string | null
  cost_usd: number
  note: string | null
  /** A pilot is built first in its family; a follower after the family is released. */
  role?: 'pilot' | 'follower' | null
  /** A work order's target: what it came to (changed, unchanged, skipped, needs_decision, failed). */
  outcome?: Outcome | null
  family?: string | null
  /** Why it got its role, and how its model started (a copy of, or new beside, a released model). */
  plan?: {
    why?: string
    start?: {
      strategy: 'new' | 'copy'
      reason: string
      precedent?: { database: string; product?: string | null }
    }
  } | null
  /** Why its model is outdated: what changed while it was built, or later. */
  stale_reason?: string | null
}

export interface RunDetail extends Omit<RunSummary, 'tasks' | 'finished'> {
  note: string | null
  /** What the run was started under, frozen with its profile revision. */
  limits?: { workers: number; budget_usd: number; cap_usd: number; follower_cap_usd?: number }
  /** Pilots first, then the series once a person has released their families. */
  phase?: 'pilots' | 'series' | null
  /** A person's release of families is all that is left for it to go on (whatever paused it). */
  waiting_for_release?: boolean
  /** Tasks per state, and how many there are: the board pages the tasks themselves (`runApi.tasks`). */
  counts: Record<string, number>
  total: number
  /** The pilot wave in figures: pilots, how many are built, their families and how many were released. */
  pilots?: {
    total: number
    built: number
    families: number
    released: number
    /** Of those released, how many the run released itself; how many wait for a person; whether it releases itself. */
    auto?: number
    held?: number
    automatic?: boolean
  }
  /** A run that builds models, or one that changes them for a work order. */
  kind?: 'build' | 'maintenance'
  /** What of the profile and fixed rules it builds against changed since it started, e.g. "profile (system
   *  boundary)"; empty once it has ended (backend runs.py `get_run`). */
  moved_on?: string[]
}

/** Which tasks the board's table shows (backend runs.py `SHOW`). */
export type TaskShow = 'all' | 'working' | 'attention' | 'waiting' | 'finished' | 'other'

/** The groups of a run's products, with the task states each one counts (backend runs.py `SHOW`): the
 *  filter over the board's table and the bar in its head. */
export const TASK_GROUPS: Array<{ key: TaskShow; label: string; states: string[] | null }> = [
  { key: 'all', label: 'All', states: null },
  { key: 'working', label: 'Working', states: ['provisioning', 'running', 'gating', 'publishing'] },
  { key: 'attention', label: 'Need you', states: ['waiting_for_decision', 'needs_attention', 'failed'] },
  { key: 'waiting', label: 'Waiting', states: ['queued', 'interrupted'] },
  { key: 'finished', label: 'Finished', states: ['finished'] },
  { key: 'other', label: 'Taken over or cancelled', states: ['taken_over', 'cancelled'] }
]

/** How many of a run's products a group holds, from its counts per state. */
export function groupCount(counts: Record<string, number>, states: string[] | null): number {
  return states
    ? states.reduce((n, s) => n + (counts[s] ?? 0), 0)
    : Object.values(counts).reduce((a, b) => a + b, 0)
}

/** Finished, needing a person, and in all: from the run's counts per state. */
export function runProgress(run: RunDetail): { finished: number; attention: number; total: number } {
  let attention = 0
  for (const [state, n] of Object.entries(run.counts)) if (TASK_STATE[state]?.tone === 'warn') attention += n
  return { finished: run.counts.finished ?? 0, attention, total: run.total }
}

/** A paused run whose pilots wait for their release: it goes on by the release, not by Resume. */
export const waitsForRelease = (run: RunDetail): boolean =>
  run.state === 'interrupted' && (run.waiting_for_release ?? run.pause_rule === 'pilots')

/** The board's "Batch health" of a run (backend orchestration/run_health.py). */
export interface RunHealth {
  counts: Record<string, number>
  gate_failures: Array<{ gate: string; message: string; times: number }>
  decisions: Array<{ question: string; products: number }>
  legs: Array<{ leg: string; requests: number; cost_usd: number; dearest_usd: number }>
  pause: { rule: PauseRule; note: string } | null
}

const BASE = '/api/v1/orchestration'

export const runApi = {
  list: (portfolioId: string) =>
    api<{ runs: RunSummary[] }>('GET', `${BASE}/portfolios/${encodeURIComponent(portfolioId)}/runs`),
  /** The run without its tasks: read at every step of a run, whatever its size. */
  get: (runId: string) => api<RunDetail>('GET', `${BASE}/runs/${encodeURIComponent(runId)}?tasks=false`),
  tasks: (runId: string, q: { show: TaskShow; q?: string; offset: number; limit: number }) => {
    const params = new URLSearchParams({ show: q.show, offset: String(q.offset), limit: String(q.limit) })
    if (q.q?.trim()) params.set('q', q.q.trim())
    return api<{ tasks: RunTask[]; total: number; offset: number; limit: number }>(
      'GET',
      `${BASE}/runs/${encodeURIComponent(runId)}/tasks?${params}`
    )
  },
  health: (runId: string) => api<RunHealth>('GET', `${BASE}/runs/${encodeURIComponent(runId)}/health`)
}

/** Why a paused run waits, in a few words before its note. */
export const PAUSE_RULE_LABEL: Record<PauseRule, string> = {
  user: 'Paused by you',
  budget: 'Budget',
  family_red: 'Family needs a look',
  same_gate: 'Same check failing',
  provider: 'Provider trouble',
  restart: 'App was closed',
  off: 'Mode switched off',
  error: 'Error',
  pilots: 'Pilots built',
  decisions: 'Decisions answered'
}

/** Why a paused run waits: the rule's label before the run's own sentence — except where the sentence says
 *  it already ("Paused by you."). */
export const pauseReason = (rule: PauseRule, note: string | null): string =>
  !note ? PAUSE_RULE_LABEL[rule] : rule === 'user' ? note : `${PAUSE_RULE_LABEL[rule]}: ${note}`

/** What a worker does now, as the board says it. */
export const WORKER_STEP_LABEL: Record<WorkerStep, string> = {
  provisioning: 'Creating the model',
  working: 'Building',
  checking: 'Checking',
  publishing: 'Publishing for review',
  'waiting for budget': 'Waiting for budget',
  stopping: 'Stopping',
  'handing over': 'Handing over'
}

/** What each request leg of a turn is, as "where the money went" names it. */
export const LEG_LABEL: Record<string, string> = {
  main: 'Building',
  research: 'Research',
  review: 'Review',
  summary: 'History summaries'
}

export const RUN_STATE_LABEL: Record<RunState, string> = {
  running: 'Working',
  interrupted: 'Paused',
  done: 'Done',
  cancelled: 'Cancelled'
}

/** A task's state in a person's words; the colour class groups them by what they ask of you. */
export const TASK_STATE: Record<string, { label: string; tone: '' | 'busy' | 'ok' | 'warn' | 'bad' }> = {
  queued: { label: 'Waiting', tone: '' },
  provisioning: { label: 'Creating the model', tone: 'busy' },
  running: { label: 'Building', tone: 'busy' },
  gating: { label: 'Checking', tone: 'busy' },
  publishing: { label: 'Checking', tone: 'busy' },
  waiting_for_decision: { label: 'Needs a decision', tone: 'warn' },
  interrupted: { label: 'Paused', tone: '' },
  needs_attention: { label: 'Needs attention', tone: 'warn' },
  taken_over: { label: 'Taken over', tone: '' },
  failed: { label: 'Failed', tone: 'bad' },
  cancelled: { label: 'Cancelled', tone: '' },
  finished: { label: 'Finished', tone: 'ok' }
}

/** What a product's model is, as the product table shows it. */
export const MODEL_STATE_LABEL: Record<string, string> = {
  incomplete: 'Being built',
  needs_review: 'Ready for review',
  accepted: 'Accepted',
  stale: 'Outdated'
}

export const usd = (n: number | null | undefined): string => `$${(n ?? 0).toFixed(2)}`
