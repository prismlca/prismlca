/**
 * `wrong_family`: a worker whose product is not of its family's kind says so before it builds anything, and the
 * product waits for a person to move it (backend family_report.py). The backend says first whether it may, and
 * which model to delete; then that model is deleted (its copy, or the worker's own start — never a published
 * model), and only then is the report recorded: the task lets go of the deleted model and of its start, and the
 * attempt ends waiting. A failure on the way never records a report while the model still stands; a report asked
 * for again after its answer was lost finds the model gone and only records it.
 */
import { CoreError, deleteModel, type Transport } from './coreCalls'
import { attempts } from './runRecords'

export interface WrongFamilyDeps {
  api: Transport
  taskId: string
  attemptId: string
  /** The attempt's turn: the deletion lands in the audit under it. */
  turn: string
}

export type WrongFamilyAnswer = string | { result: string; terminal: true }

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))
/** Refusals whose sentence tells the worker what to do instead. */
const REFUSALS = new Set(['family_report_invalid', 'family_report_kept', 'family_report_model_stands'])

function ended(family: string | null): { result: string; terminal: true } {
  const where = family ? `to “${family}”` : 'to a family'
  return {
    result:
      `Recorded. The product waits for a person to move it ${where}; it is built there afterwards. ` +
      'Build nothing more: this attempt ends here.',
    terminal: true
  }
}

export async function reportWrongFamily(
  d: WrongFamilyDeps,
  family: string,
  reason: string
): Promise<WrongFamilyAnswer> {
  const body = { attempt_id: d.attemptId, family, reason }
  let may: Awaited<ReturnType<typeof attempts.wrongFamily>>
  try {
    may = await attempts.wrongFamily(d.api, d.taskId, { ...body, check: true })
  } catch (e) {
    if (e instanceof CoreError && REFUSALS.has(e.code ?? '')) return e.message
    throw e
  }
  if (may.already) return ended(may.family)
  if (may.database) {
    try {
      await deleteModel(d.api, may.database, d.turn)
    } catch (e) {
      return (
        `The model “${may.database}” could not be deleted, or its answer was lost: ${message(e)} Nothing is ` +
        'recorded. Call wrong_family again now, before you change anything.'
      )
    }
  }
  try {
    const rec = await attempts.wrongFamily(d.api, d.taskId, body)
    return ended(rec.family)
  } catch (e) {
    if (e instanceof CoreError && REFUSALS.has(e.code ?? '')) return e.message
    return (
      `${may.database ? `The model “${may.database}” is deleted, but recording` : 'Recording'} the report ` +
      `failed: ${message(e)} Call wrong_family again before anything else; it records the report and deletes ` +
      'nothing more.'
    )
  }
}
