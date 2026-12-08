/**
 * An outdated model given back to review without a run (backend orchestration/returning.py): calculated again as
 * it is, never changed. The backend says whether the model still goes back — what moved on since it was built may
 * be only its indicators, or an edit outside a run — and against which profile. The gates that need no AI worker
 * then check it (gates.ts `recomputeGates`), its review signals are measured as after a work order's plan, and the
 * backend puts it back in review, or leaves it outdated with what failed.
 */
import { call, type Transport } from './coreCalls'
import { recomputeGates } from './gates'
import { signalsAfter } from './maintenanceWork'
import type { Measured, ReviewSignals } from './reviewSignals'
import { tasks, type GateReport, type Profile, type TaskRecord } from './runRecords'
import type { TaskEnv, TaskOutcome } from './taskWork'

const enc = encodeURIComponent
const R = '/api/v1/orchestration'
const OK: TaskOutcome = { kind: 'ok' }

type Held = Pick<TaskRecord, 'id' | 'lease'>

/** Whether the model still goes back; if it does, the model and the current profile, its indicators resolved. */
export type Begun =
  | { done: true; outcome: string; note?: string }
  | { done: false; model: string; profile: Profile }

export const returning = {
  begin: (api: Transport, task: Held) =>
    call<Begun>(api, 'POST', `${R}/tasks/${enc(task.id)}/back-to-review/begin`, { lease: task.lease }),
  /** Back in review with what was measured, or outdated still: inside the run's commit boundary. */
  settle: (api: Transport, task: Held, report: GateReport, signals?: ReviewSignals) =>
    call<{ outcome: string; note?: string }>(
      api,
      'POST',
      `${R}/tasks/${enc(task.id)}/back-to-review/settle`,
      {
        lease: task.lease,
        report,
        signals
      }
    )
}

export async function workRecompute(env: TaskEnv, task: TaskRecord): Promise<TaskOutcome> {
  const { api } = env
  env.step('provisioning')
  const begun = await returning.begin(api, task)
  if (begun.done) return OK
  const db = begun.model
  env.inHand(null, db)
  env.step('checking')
  const measured: Measured = {}
  const report = await recomputeGates({ api, database: db, profile: begun.profile, measured })
  // Stopped while checking: the task waits; taken up again, it checks from the start (it changed nothing).
  if (env.halted()) {
    await tasks.move(api, task, ['provisioning'], 'interrupted')
    return OK
  }
  env.step('publishing')
  const signals = report.passed ? await signalsAfter(env, task, db, begun.profile, measured) : undefined
  await returning.settle(api, task, report, signals)
  return OK
}
