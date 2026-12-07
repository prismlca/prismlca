/**
 * The records of a work order's targets, read and moved through the mode's own routes (backend
 * orchestration/work_order_routes.py, maintenance.py): a target's backup and journal of operations, what each
 * operation finds in the model, its close, the target's end, and putting a backup back. Every move of a
 * target names the lease the worker holds, as the run's other records do (runRecords.ts).
 */
import { call, type Transport } from './coreCalls'
import type { ReviewSignals } from './reviewSignals'
import type { GateReport, TaskRecord } from './runRecords'
import type { WorkOrderOp } from './workOrderBriefing'

const enc = encodeURIComponent
const R = '/api/v1/orchestration'

/** One journaled operation: a step of the plan with the absolute value it sets, under a stable id. */
export interface JournalOp extends WorkOrderOp {
  id: string
  /** `planned` until closed; `done` or `conflict` after. */
  state: string
  outcome: string | null
}

export type Begun =
  | { done: true; outcome: string }
  | { done: false; model: string; birth: string; backup_id: string; ops: JournalOp[] }

/** What an operation finds in the model: the value the dry run read, the one it sets, or neither. */
export type OpState = { id: string; state: 'before' | 'after' | 'other'; now: unknown }

export type OpOutcome = 'applied' | 'already' | 'conflict' | 'failed'

type Held = Pick<TaskRecord, 'id' | 'lease'>

export const maintenance = {
  /** Back the model up and write its operations down (safe to repeat: the same backup, the same journal). */
  begin: (api: Transport, task: Held) =>
    call<Begun>(api, 'POST', `${R}/tasks/${enc(task.id)}/maintenance/begin`, { lease: task.lease }),
  opState: (api: Transport, task: Held, op: string) =>
    call<OpState>(
      api,
      'GET',
      `${R}/tasks/${enc(task.id)}/maintenance/ops/${enc(op)}/state?lease=${task.lease}`
    ),
  closeOp: (api: Transport, task: Held, op: string, outcome: OpOutcome, note?: string) =>
    call<{ id: string; state: string; outcome: string }>(
      api,
      'POST',
      `${R}/tasks/${enc(task.id)}/maintenance/ops/${enc(op)}/close`,
      { lease: task.lease, outcome, ...(note ? { note: note.slice(0, 1000) } : {}) }
    ),
  /** The target's end: changed, unchanged or failed, with the binding moved accordingly. */
  settle: (api: Transport, task: Held, report: GateReport, signals?: ReviewSignals) =>
    call<{ outcome: string; binding_state: string }>(
      api,
      'POST',
      `${R}/tasks/${enc(task.id)}/maintenance/settle`,
      { lease: task.lease, report, signals }
    )
}

/** What putting a backup back needs: the restore operation's id (the core files the restore under it), the
 *  model, the restore point, the content the model must hold now, and whether to restore over a change. */
export interface RestorePlan {
  op_id: string
  model: string
  point: Record<string, unknown>
  expect_content: string | null
  force: boolean
}

export const backups = {
  planRestore: (api: Transport, backupId: string, requestId: string) =>
    call<RestorePlan>(api, 'POST', `${R}/backups/${enc(backupId)}/restore-plan`, { request_id: requestId }),
  restored: (api: Transport, backupId: string, opId: string) =>
    call<{ binding_state: string }>(api, 'POST', `${R}/backups/${enc(backupId)}/restored`, { op_id: opId }),
  restoreFailed: (api: Transport, backupId: string, opId: string, note: string) =>
    call<unknown>(api, 'POST', `${R}/backups/${enc(backupId)}/restore-failed`, {
      op_id: opId,
      note: note.slice(0, 1000)
    })
}
