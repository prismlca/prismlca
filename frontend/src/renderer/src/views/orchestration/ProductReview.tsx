/**
 * The review part of the product panel: the model's light and priority with why, the worker's own score and concerns,
 * what changed since a run built it when it went back to review without one, Accept while the model waits for
 * review, how the model stands against its references, making it its family's anchor, and the product's supplier
 * value.
 */
import { useState } from 'react'

import { acceptText } from './acceptText'
import AnchorAction from './AnchorAction'
import { AfterBuildLine } from './ReviewItem'
import ReferenceLines from './ReferenceLines'
import { reviewApi, type ProductScore } from './reviewApi'
import ScoreReasons, { LightChip } from './ScoreReasons'
import SupplierValueFields from './SupplierValueFields'
import { ConcernsText, CopiedConcernsText } from './WorkerConcerns'

interface Props {
  portfolioId: string
  productId: string
  score: ProductScore | null
  methods: string[][]
  onChanged: () => void
}

export default function ProductReview({
  portfolioId,
  productId,
  score,
  methods,
  onChanged
}: Props): JSX.Element {
  const [outcome, setOutcome] = useState<string[] | null>(null)
  const [busy, setBusy] = useState(false)
  const waiting = score?.state === 'needs_review' && !!score.binding_id

  const accept = (): void => {
    setBusy(true)
    reviewApi
      .accept(portfolioId, [score!.binding_id!])
      .then((res) => setOutcome(acceptText(res.results, res.accepted)))
      .catch((e: unknown) => setOutcome([e instanceof Error ? e.message : String(e)]))
      .finally(() => {
        setBusy(false)
        onChanged()
      })
  }

  return (
    <>
      <div className="subj-subhead">Review</div>
      {score?.light ? (
        <>
          <p className="orch-detail-family">
            <LightChip light={score.light} priority={score.priority} /> review priority {score.priority} of
            100
            {score.self_score != null ? ` · the worker's own score ${score.self_score}` : ''}
          </p>
          <ConcernsText of={score} />
          <CopiedConcernsText of={score} />
          <ScoreReasons reasons={score.reasons} />
          {score.after_build && score.state !== 'stale' ? <AfterBuildLine after={score.after_build} /> : null}
        </>
      ) : (
        <p className="hint-sm">No model to review yet.</p>
      )}
      {waiting ? (
        <button className="btn sm primary" aria-label="Accept this model" disabled={busy} onClick={accept}>
          Accept
        </button>
      ) : null}
      {outcome ? (
        <div className="wb-note orch-outcome" onClick={() => setOutcome(null)}>
          {outcome.map((line, i) => (
            <div key={i}>{line}</div>
          ))}
        </div>
      ) : null}

      <div className="subj-subhead">Reference values</div>
      <ReferenceLines checks={score?.reference_check} />
      {score?.binding_id && (score.state === 'accepted' || waiting) ? (
        <AnchorAction
          bindingId={score.binding_id}
          waiting={waiting}
          isAnchor={score.reference_check?.anchor?.state === 'is_anchor'}
          onChanged={onChanged}
        />
      ) : null}
      <SupplierValueFields
        productId={productId}
        supplier={score?.supplier ?? null}
        methods={methods}
        onChanged={onChanged}
      />
    </>
  )
}
