/**
 * A work order's target carried out without an AI worker: the plan's steps, exactly as the dry run
 * materialized them, written through the core one by one. Nothing is computed again here — each step names
 * the value the model held when the dry run read it and the absolute value it is to hold.
 *
 * Before anything is written the backend backs the model up and writes the steps down under stable ids
 * (maintenance.py `begin`). Each step is then looked at just before it is written: holding the value the dry
 * run read, it is written under its own id, so the audit log files it there; already holding the new value
 * (a write whose answer was lost, a run taken up again), it is closed as already done; holding anything else,
 * it is a conflict, and the target stops there — a person looks at it, and the backup puts it back. Taken up
 * again after an interruption, the same backup and the same steps come back, and only what is open runs.
 *
 * Then the gates that tell whether the change broke the model, and the target's end: changed, unchanged or
 * failed (maintenance.py `settle`).
 */
import { health, reviewEvidence, writeStep } from './coreCalls'
import { maintenanceGates } from './gates'
import { maintenance, type JournalOp } from './maintenanceRecords'
import { collectSignals, type Measured, type ReviewSignals } from './reviewSignals'
import { tasks, type GateReport, type Profile, type TaskRecord } from './runRecords'
import type { TaskEnv, TaskOutcome } from './taskWork'

const OK: TaskOutcome = { kind: 'ok' }

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

const show = (v: unknown): string => (v === undefined ? '(nothing)' : JSON.stringify(v))

/** Carry one step out. False when the target stops here (a conflict, or a write that failed). */
async function carryOut(env: TaskEnv, task: TaskRecord, db: string, op: JournalOp): Promise<boolean> {
  const { api } = env
  const found = await maintenance.opState(api, task, op.id)
  if (found.state === 'after') {
    await maintenance.closeOp(api, task, op.id, 'already')
    return true
  }
  if (found.state === 'other') {
    await maintenance.closeOp(
      api,
      task,
      op.id,
      'conflict',
      `The model holds ${show(found.now)}: neither what the dry run read (${show(op.before)}) nor what the ` +
        'step sets.'
    )
    return false
  }
  let refused: string | null = null
  try {
    await writeStep(api, db, op, op.id)
  } catch (e) {
    refused = message(e)
  }
  // The model tells what happened: a write whose answer was lost may have taken, and one that was answered
  // may not hold (a value something else overrides).
  const now = await maintenance.opState(api, task, op.id).catch(() => null)
  if (now?.state !== 'after') {
    const why =
      refused ?? `The step was written, but the model holds ${show(now?.now)} instead of what it sets.`
    await maintenance.closeOp(api, task, op.id, 'failed', why)
    return false
  }
  await maintenance.closeOp(api, task, op.id, 'applied')
  return true
}

export async function workPlan(env: TaskEnv, task: TaskRecord): Promise<TaskOutcome> {
  const { api } = env
  env.step('provisioning')
  const begun = await maintenance.begin(api, task)
  if (begun.done) return OK
  const db = begun.model
  env.inHand(null, db)
  const profile = (await tasks.briefing(api, task.id)).profile.body
  // What a plan is not asked to repair: the health errors the model had before its steps.
  const healthBefore = (await health(api, db).catch(() => null))?.summary?.error ?? 0
  env.step('working')
  let whole = true
  for (const op of begun.ops) {
    if (op.state !== 'planned') {
      whole &&= op.state === 'done'
      continue
    }
    if (!whole) break
    // Stopped between two steps: the task waits; taken up again, the journal says what is left.
    if (env.halted()) {
      await tasks.move(api, task, ['provisioning'], 'interrupted')
      return OK
    }
    whole = await carryOut(env, task, db, op)
  }
  let report: GateReport = { passed: false, first: 'A step was not carried out.', gates: [] }
  const measured: Measured = {}
  if (whole) {
    env.step('checking')
    report = await maintenanceGates({ api, database: db, profile, healthBefore, measured })
    if (env.halted()) {
      await tasks.move(api, task, ['provisioning'], 'interrupted')
      return OK
    }
  }
  env.step('publishing')
  const signals = report.passed ? await signalsAfter(env, task, db, profile, measured) : undefined
  await maintenance.settle(api, task, report, signals)
  return OK
}

/** The review signals of a model no AI worker touched: a plan carried out on it, or the model given back to
 *  review without a run (recomputeWork.ts). Neither answers the model's assumptions or its last review's findings,
 *  so both are carried over as they stand rather than published as gone: the assumptions still in the model,
 *  weighed again against its new result, and the findings of its last review. */
export async function signalsAfter(
  env: TaskEnv,
  task: TaskRecord,
  db: string,
  profile: Profile,
  measured: Measured
): Promise<ReviewSignals> {
  const { api } = env
  const lead = measured.results?.[0]?.method ?? profile.methods?.[0] ?? null
  measured.review ??= await reviewEvidence(api, db).catch(() => null)
  const assumptions = await tasks.assumptions(api, task.id).catch(() => [])
  return collectSignals(api, db, measured, lead, assumptions)
}
