/**
 * The batch run of this process: at most one at a time, started (or resumed) only by a click — a restart
 * leaves every run waiting (backend `runs.sweep_after_restart`). The run itself, its workers and its
 * operations live in batchRun.ts; here is what the IPC handlers, the keep-awake rule and the settings
 * mirror reach: start, the operations by run id, and the live state for the board.
 */
import { getActiveProvider } from '../ai/providers/state'
import type { RunHost } from '../ai/runHost'
import type { CostSample } from '../ai/stream'
import type { AgentEvent } from '../ai/agent'
import type { Skill } from '../ai/systemPrompt'
import { getSettings } from '../settings'
import { MAX_WORKERS, type ReleaseDecision, type RunLive } from '../../shared/orchestration'
import { BatchRun } from './batchRun'
import { acquireWorkspace, CoreError, type Transport } from './coreCalls'
import { BudgetBook, DEFAULT_CAP_USD, DEFAULT_WORKERS, surchargeOf } from './costs'
import { runs } from './runRecords'
import { sortingOutside } from './knowledgeSorting'
import { researchingOutside } from './referenceResearch'
import { OFF, onSwitchedOff } from './runs'

export interface SchedulerDeps {
  /** The backend transport, without a token (the run adds its own). */
  apiRequest: Transport
  host: RunHost
  emit: (ev: AgentEvent) => void
  /** The month's usage ledger (ai/usage.ts); the run books its own ledger beside it. */
  recordUsage: (modelId: string, u: CostSample) => void
  getSkills: () => Promise<Skill[]>
  /** A run changed: the window reloads it. */
  notify: (runId: string) => void
}

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

let active: BatchRun | null = null
/** From startRun's checks until the run holds the workspace: set before the first await, so a literature research
 *  asked for meanwhile (referenceIpc.ts) sees the run coming and does not send a request the run would refuse. */
let starting = false

/** Whether a batch run works, or is starting, in this process (main/keepAwake.ts, referenceIpc.ts). */
export const batchRunning = (): boolean => active !== null || starting

export const activeRunId = (): string | null => active?.runId ?? null

/** The working run as the board shows it, or null. */
export const liveRun = (): RunLive | null => active?.live() ?? null

onSwitchedOff(() => {
  void active?.stopNow('off', OFF)
})

/** Start (or resume) a run: take the workspace and work through its queue. Null, or why it did not start. */
export async function startRun(deps: SchedulerDeps, runId: string): Promise<string | null> {
  if (!getSettings().orchestrationEnabled) return OFF
  if (active)
    return `The batch run “${active.title}” is still working in this workspace. Stop it first, or wait.`
  if (starting) return 'A batch run is starting in this workspace. Wait a moment.'
  if (researchingOutside())
    return 'A literature research is still working in this workspace (Results → Reference values). Wait for it to end.'
  if (sortingOutside())
    return 'Knowledge entries are being sorted by family in this workspace. Wait for that to end, or stop it on the Knowledge tab.'
  starting = true
  try {
    return await begin(deps, runId)
  } finally {
    starting = false
  }
}

async function begin(deps: SchedulerDeps, runId: string): Promise<string | null> {
  const run = await runs.get(deps.apiRequest, runId)
  const limits = run.limits
  const queued = run.tasks.filter((t) => t.state === 'queued').length
  // Never more workers than products queued.
  const workers = Math.max(1, Math.min(MAX_WORKERS, limits?.workers || DEFAULT_WORKERS, Math.max(1, queued)))
  const cap = limits?.cap_usd || DEFAULT_CAP_USD
  const book = new BudgetBook(
    limits?.budget_usd ?? 0,
    run.spent_usd || 0,
    surchargeOf(run.dearest_request_usd ?? 0, cap)
  )
  let token: string
  try {
    token = (await acquireWorkspace(deps.apiRequest, run.title)).token
  } catch (e) {
    return e instanceof CoreError ? e.message : message(e)
  }
  const batch = new BatchRun(deps, runId, run.title, token, getActiveProvider(), workers, book)
  active = batch
  batch.done = batch.run().finally(() => {
    if (active === batch) active = null
  })
  return null
}

const mine = (runId: string): BatchRun | null => (active && active.runId === runId ? active : null)

/** Stop now: every product in hand stops where it is. False when this process does not work on the run. */
export async function stopRun(runId: string): Promise<boolean> {
  const run = mine(runId)
  if (!run) return false
  await run.stopNow()
  return true
}

/** Pause: no new attempt. Answers at once; the attempts in flight end, then the workspace is free. */
export function pauseRun(runId: string): boolean {
  const run = mine(runId)
  if (!run) return false
  run.pause()
  return true
}

/** Cancel what waits; the products in hand end their attempt. Answers once what waits is cancelled. */
export async function cancelRun(runId: string): Promise<boolean> {
  const run = mine(runId)
  if (!run) return false
  await run.cancelRest()
  return true
}

/** Decide on families while the run works; null when this process does not work on the run. */
export async function releaseInRun(
  runId: string,
  decisions: ReleaseDecision[]
): Promise<{ state: string } | null> {
  const run = mine(runId)
  return run ? run.release(decisions) : null
}

/** Take one product over while the run works. False when this process does not work on the run. */
export async function takeOverTask(runId: string, taskId: string): Promise<boolean | string> {
  const run = mine(runId)
  return run ? run.takeOver(taskId) : false
}

/** Try one product again while the run works. False when this process does not work on the run. */
export async function retryInRun(runId: string, taskId: string): Promise<boolean> {
  const run = mine(runId)
  if (!run) return false
  await run.retry(taskId)
  return true
}
