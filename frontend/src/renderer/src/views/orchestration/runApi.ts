/**
 * Batch runs as the orchestration page reads them: the run records from the backend, and the words the
 * page uses for their states. Starting, stopping and resuming go through the main process
 * (`window.prism.orchestration`), because the run itself works there.
 */
import { api } from '../../lib/api'

export type RunState = 'running' | 'interrupted' | 'done' | 'cancelled'

export interface RunSummary {
  id: string
  title: string
  state: RunState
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
  database: string | null
  binding_state: string | null
  cost_usd: number
  note: string | null
}

export interface RunDetail extends Omit<RunSummary, 'tasks' | 'finished'> {
  note: string | null
  tasks: RunTask[]
}

const BASE = '/api/v1/orchestration'

export const runApi = {
  list: (portfolioId: string) =>
    api<{ runs: RunSummary[] }>('GET', `${BASE}/portfolios/${encodeURIComponent(portfolioId)}/runs`),
  get: (runId: string) => api<RunDetail>('GET', `${BASE}/runs/${encodeURIComponent(runId)}`)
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
