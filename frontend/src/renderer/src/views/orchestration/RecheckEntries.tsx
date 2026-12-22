/**
 * A knowledge re-check's target: the entries it is checked against — open for its model at the dry run, handed to
 * its worker once started —, what a pre-check said of each, and, after its run, what the worker answered for
 * each, with its reason. An entry without an answer stays open for the model and comes up in the next re-check;
 * one answered as contradicting something else waits until that is resolved on the Knowledge tab.
 */
import type { PrecheckVerdict, RecheckAnswer, RecheckEntry } from './workOrderApi'

const RESULT_LABEL: Record<RecheckAnswer['result'], string> = {
  applied: 'applied',
  satisfied: 'already followed',
  not_applicable: 'does not apply',
  unclear: 'unclear, still open'
}

const PRECHECK_LABEL: Record<PrecheckVerdict['result'], string> = {
  needs_work: 'would change the model',
  satisfied: 'already followed',
  not_applicable: 'does not apply',
  unclear: 'unclear'
}

function Precheck({ verdict: v }: { verdict: PrecheckVerdict | undefined }): JSX.Element | null {
  if (!v) return null
  return (
    <span className="hint-sm" title={`Answered by ${v.model}`}>
      Pre-check: {PRECHECK_LABEL[v.result]}
      {v.reason ? ` — ${v.reason}` : ''}
    </span>
  )
}

export function RecheckEntries({
  entries,
  precheck
}: {
  entries: RecheckEntry[]
  precheck?: PrecheckVerdict[] | null
}): JSX.Element | null {
  if (!entries.length) return null
  return (
    <ul className="orch-wo-ops" aria-label="Knowledge entries to check">
      {entries.map((e) => (
        <li key={`${e.id}@${e.version}`} title={e.statement ?? undefined}>
          {e.id} (v{e.version}) {e.topic ?? ''}
          <Precheck verdict={precheck?.find((v) => v.id === e.id && v.version === e.version)} />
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
          {a.id}:{' '}
          {a.conflicts_with?.length
            ? `unclear, contradicts ${a.conflicts_with.join(', ')} (see Contradictions on the Knowledge tab)`
            : RESULT_LABEL[a.result]}
          {a.reason ? ` — ${a.reason}` : ''}
        </li>
      ))}
    </ul>
  )
}
