/**
 * `discard_copy`: a follower whose copy is no fitting start for its product discards it and builds the model
 * anew. The backend says first whether it may (backend precedents.py `discard_copy`, `check`); then the model is
 * emptied in place (core `model/empty`), and only then is the discard recorded: every assumption on the model
 * dropped with the reason, the knowledge uses removed, the start now "new" with the same precedent to read, so a
 * later attempt is briefed that way. A failure on the way never records a model as discarded that still holds its
 * copy. The study is filled in from the profile again, as provision.ts does for a new model, and the worker is told
 * what a model built new is briefed with (briefing.ts).
 *
 * Once emptied, the model is never emptied again within the attempt: the worker may be rebuilding it by then. An
 * emptying whose answer was lost is asked for again with the copy's model hash, so it empties nothing built since.
 */
import { CoreError, emptyModel, modelBrief, modelState, setStudy, type Transport } from './coreCalls'
import { precedents, type TaskStart } from './consistencyRecords'
import { precedentBlock } from './precedentBriefing'
import { studyPrefill } from './provision'
import type { Briefing } from './runRecords'

export interface DiscardDeps {
  api: Transport
  taskId: string
  attemptId: string
  /** The attempt's turn: the emptying and the study land in the audit under it. */
  turn: string
  profile: Briefing['profile']['body']
  /** The start the briefing gave: the copy and the released model it came from. */
  start: TaskStart
  /** The model was emptied: the window redraws it. */
  onEmptied?: (database: string) => void
}

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

/** What one attempt's discard_copy keeps between calls. */
interface DiscardState {
  /** The copy's model hash, taken before the first emptying. */
  copy?: string
  emptied: boolean
  /** The study was filled in and the worker briefed: the discard is complete. */
  finished: boolean
}

type DiscardRecord = Awaited<ReturnType<typeof precedents.discard>>

/** The attempt's discard_copy: one per attempt, since it keeps whether the model was emptied already. */
export function discarder(d: DiscardDeps): (reason: string) => Promise<string> {
  const state: DiscardState = { emptied: false, finished: false }
  return (reason) => discardCopy(d, reason, state)
}

async function discardCopy(d: DiscardDeps, reason: string, state: DiscardState): Promise<string> {
  let may: DiscardRecord
  try {
    may = await precedents.discard(d.api, d.taskId, d.attemptId, reason, true)
  } catch (e) {
    if (e instanceof CoreError && e.code === 'discard_invalid') return e.message
    throw e
  }
  if (may.already) {
    // Recorded, but its answer was lost before the study and the briefing: they come now.
    if (state.emptied && !state.finished) return finish(d, may, state)
    return `The copy is already discarded and “${may.database}” was emptied; nothing was emptied again. Go on building it.`
  }
  if (!state.emptied) {
    try {
      state.copy ??= (await modelState(d.api, may.database)).model
      await emptyModel(d.api, may.database, state.copy, d.turn)
    } catch (e) {
      if (e instanceof CoreError && e.code === 'empty_precondition')
        return (
          `The model “${may.database}” changed since you first asked to discard it: nothing was emptied and ` +
          'nothing is recorded. Build on the model as it is.'
        )
      return (
        `The model “${may.database}” could not be emptied, or its answer was lost: ${message(e)} Nothing is ` +
        'recorded. Call discard_copy again now, before you change anything: it empties the model only while ' +
        'it is still the copy, and records an emptying that did happen.'
      )
    }
    state.emptied = true
    d.onEmptied?.(may.database)
  }
  let rec: DiscardRecord
  try {
    rec = await precedents.discard(d.api, d.taskId, d.attemptId, reason)
  } catch (e) {
    return (
      `The model “${may.database}” is empty, but recording the discard failed: ${message(e)} ` +
      'Call discard_copy again before you build anything; it will not empty the model again.'
    )
  }
  return finish(d, rec, state)
}

/** After the record: the study from the profile, and the worker told what a model built new starts from. */
async function finish(d: DiscardDeps, rec: DiscardRecord, state: DiscardState): Promise<string> {
  const prefill = studyPrefill(d.profile)
  const studied = Object.keys(prefill).length
    ? await setStudy(d.api, rec.database, prefill, d.turn).then(
        () => true,
        () => false
      )
    : true
  state.finished = true
  const precedent = d.start.precedent ?? rec.precedent
  const brief = precedent ? await modelBrief(d.api, precedent.database).catch(() => '') : ''
  return [
    'Discarded.',
    studied
      ? `The model “${rec.database}” is empty now except for its study, which the run filled in from the profile.`
      : `The model “${rec.database}” is empty now; filling in its study from the profile failed, so write the study yourself.`,
    ...(rec.already
      ? []
      : [
          `${rec.assumptions} assumption(s) it came with or you recorded on it are dropped with your reason.`
        ]),
    'Build the model new for THIS product from its own data. A person reads your reason on the review list.',
    ...(precedent && brief ? ['', precedentBlock({ ...d.start, strategy: 'new', precedent }, brief)] : [])
  ].join('\n')
}
