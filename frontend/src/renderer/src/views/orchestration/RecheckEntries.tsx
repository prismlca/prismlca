/**
 * A knowledge re-check's target: the entries it is checked against — open for its model at the dry run, handed to
 * its worker once started —, what a pre-check said of each, and, after its run, what the worker answered for
 * each, with its reason. An entry without an answer stays open for the model and comes up in the next re-check;
 * one answered as contradicting something else waits until that is resolved on the Knowledge tab.
 */
import {
  workOrderApi,
  type PrecheckVerdict,
  type RecheckAnswer,
  type RecheckEntry,
  type WorkOrder,
  type WorkTarget
} from './workOrderApi'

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

/** A target a person left out of a draft on the pre-check's word: a click gives it to the worker after all. Once
 *  started, its result says so. */
export function LeftOut({
  order,
  target: t,
  onOrder,
  onError
}: {
  order: WorkOrder
  target: WorkTarget
  onOrder: (order: WorkOrder) => void
  onError: (message: string) => void
}): JSX.Element | null {
  if (order.state !== 'draft') return null
  return (
    <div className="orch-wo-row">
      <span className="hint-sm">No AI worker: the pre-check found nothing to change.</span>
      <button
        className="btn sm"
        aria-label={`Check ${t.product_name ?? t.product_id} after all`}
        onClick={() =>
          void workOrderApi
            .leaveOut(order.id, false, t.product_id)
            .then(onOrder)
            .catch((e: unknown) => onError(e instanceof Error ? e.message : String(e)))
        }
      >
        Check after all
      </button>
    </div>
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
