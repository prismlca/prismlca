/**
 * A knowledge re-check's target: the entries it is checked against — open for its model at the dry run, handed to
 * its worker once started — and, after its run, what the worker answered for each, with its reason. An entry
 * without an answer stays open for the model and comes up in the next re-check.
 */
import type { RecheckAnswer, RecheckEntry } from './workOrderApi'

const RESULT_LABEL: Record<RecheckAnswer['result'], string> = {
  applied: 'applied',
  satisfied: 'already followed',
  not_applicable: 'does not apply',
  unclear: 'unclear, still open'
}

export function RecheckEntries({ entries }: { entries: RecheckEntry[] }): JSX.Element | null {
  if (!entries.length) return null
  return (
    <ul className="orch-wo-ops" aria-label="Knowledge entries to check">
      {entries.map((e) => (
        <li key={`${e.id}@${e.version}`} title={e.statement ?? undefined}>
          {e.id} (v{e.version}) {e.topic ?? ''}
        </li>
      ))}
    </ul>
  )
}

export function RecheckAnswers({ answers }: { answers: RecheckAnswer[] }): JSX.Element | null {
  if (!answers.length) return null
  return (
    <ul className="orch-wo-ops" aria-label="What the AI worker answered">
      {answers.map((a) => (
        <li key={`${a.id}@${a.version}`}>
          {a.id}: {RESULT_LABEL[a.result]}
          {a.reason ? ` — ${a.reason}` : ''}
        </li>
      ))}
    </ul>
  )
}
