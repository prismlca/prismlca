/**
 * The batch run in this process: one worker, one run at a time, holding the workspace reservation from
 * its first task to its last.
 *
 * While it works, it drives the chat of the task in hand (ai/runHost.ts): the chat shows who drives it,
 * refuses what the window would send into it, and offers Stop and Take over — both this run's operations.
 * Stop pauses the run where it is: the turn is aborted, no gate starts, the task and the queue wait as
 * `interrupted` until a resume. Take over is Stop plus handing the task's model to the person: the task
 * ends as `taken_over`. Switching the mode off stops the run the same way. Either way the run gives the
 * workspace back only after its own work has settled, so nothing it started can still write afterwards.
 */
import type { AgentDeps, AgentEvent } from '../ai/agent'
import { getActiveProvider } from '../ai/providers/state'
import type { RunHost } from '../ai/runHost'
import type { Skill } from '../ai/systemPrompt'
import { getSettings } from '../settings'
import { acquireWorkspace, CoreError, releaseWorkspace, type Transport } from './coreCalls'
import { runs, tasks } from './runRecords'
import { OFF, onSwitchedOff } from './runs'
import { workTask, type TaskOutcome } from './taskWork'
import { withToken } from './workerHost'

export interface SchedulerDeps {
  /** The backend transport, without a token (the run adds its own). */
  apiRequest: Transport
  host: RunHost
  emit: (ev: AgentEvent) => void
  recordUsage: AgentDeps['recordUsage']
  getSkills: () => Promise<Skill[]>
  /** A run changed: the window reloads it. */
  notify: (runId: string) => void
}

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

class BatchRun {
  private stopping: string | null = null
  private takeOverTask: string | null = null
  private current: { chatId: string; taskId: string } | null = null
  done: Promise<void> = Promise.resolve()

  constructor(
    private readonly deps: SchedulerDeps,
    readonly runId: string,
    readonly title: string,
    private readonly token: string
  ) {}

  private readonly api: Transport = (...args) => withToken(this.deps.apiRequest, this.token)(...args)

  halted = (): boolean => this.stopping !== null || !getSettings().orchestrationEnabled

  /** Pause the run; resolves once its work has settled and the workspace is free. */
  async stop(why = 'Stopped by you.'): Promise<void> {
    this.stopping ??= why
    if (this.current) await this.deps.host.cancel(this.current.chatId)
    await this.done
  }

  /** Stop, and hand the task in hand to the person at the window. */
  async takeOver(): Promise<void> {
    this.takeOverTask ??= this.current?.taskId ?? null
    await this.stop('Taken over in the chat.')
  }

  private drive = (chatId: string | null, taskId: string): void => {
    if (chatId) {
      this.current = { chatId, taskId }
      this.deps.host.setDriver(chatId, {
        kind: 'batch-run',
        id: this.runId,
        label: `the batch run “${this.title}”`,
        takeOver: () => this.takeOver(),
        stop: () => this.stop()
      })
    } else if (this.current) {
      this.deps.host.setDriver(this.current.chatId, null)
      this.current = null
    }
  }

  async loop(): Promise<void> {
    const api = this.api
    let outcome: TaskOutcome = 'ok'
    let failure: string | null = null
    try {
      while (!this.halted() && outcome === 'ok') {
        const task = await runs.next(api, this.runId)
        if (!task) break
        try {
          outcome = await workTask(
            {
              api,
              token: this.token,
              host: this.deps.host,
              provider: this.provider,
              emit: this.deps.emit,
              recordUsage: this.deps.recordUsage,
              liveSkills: this.deps.getSkills,
              halted: this.halted,
              drive: this.drive
            },
            task
          )
        } catch (e) {
          // The task is left where the failure found it; it waits as interrupted, and the run stops so a
          // person sees why before anything else is spent.
          failure = message(e)
          await tasks
            .move(api, task, ['provisioning', 'running', 'gating', 'publishing'], 'interrupted', {
              note: failure.slice(0, 2000)
            })
            .catch(() => undefined)
          this.deps.notify(this.runId)
          break
        }
        this.deps.notify(this.runId)
      }
    } catch (e) {
      failure = message(e)
    } finally {
      const note =
        failure ??
        (outcome === 'budget'
          ? 'Stopped before the next product: the run’s budget would be overspent.'
          : !getSettings().orchestrationEnabled
            ? OFF
            : this.stopping)
      if (note) await runs.setState(api, this.runId, 'interrupted', note).catch(() => undefined)
      if (this.takeOverTask) await tasks.takeOver(api, this.takeOverTask).catch(() => undefined)
      await releaseWorkspace(this.deps.apiRequest, this.token).catch(() => undefined)
      this.drive(null, '')
      this.deps.notify(this.runId)
    }
  }

  /** Bound for the whole run: a switch in Settings while it works changes the next run, not this one. */
  private readonly provider = getActiveProvider()
}

let active: BatchRun | null = null

/** Whether a batch run works in this process (main/keepAwake.ts). */
export const batchRunning = (): boolean => active !== null

export const activeRunId = (): string | null => active?.runId ?? null

onSwitchedOff(() => {
  void active?.stop(OFF)
})

/** Start (or resume) a run: take the workspace and work through its queue. Null, or why it did not start. */
export async function startRun(deps: SchedulerDeps, runId: string): Promise<string | null> {
  if (!getSettings().orchestrationEnabled) return OFF
  if (active)
    return `The batch run “${active.title}” is still working in this workspace. Stop it first, or wait.`
  const run = await runs.get(deps.apiRequest, runId)
  let token: string
  try {
    token = (await acquireWorkspace(deps.apiRequest, run.title)).token
  } catch (e) {
    return e instanceof CoreError ? e.message : message(e)
  }
  const batch = new BatchRun(deps, runId, run.title, token)
  active = batch
  batch.done = batch.loop().finally(() => {
    if (active === batch) active = null
  })
  return null
}

/** Stop the active run if it is this one; resolves once the workspace is free. */
export async function stopRun(runId: string): Promise<boolean> {
  if (!active || active.runId !== runId) return false
  await active.stop()
  return true
}
