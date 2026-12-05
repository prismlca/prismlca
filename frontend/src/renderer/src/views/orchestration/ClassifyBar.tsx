/**
 * Where classification stands, and the run that proposes families for the products that have none.
 * The run costs money, so the button says how much before it is pressed; it starts only on that click
 * and can be stopped, keeping what was already answered.
 */
import { useEffect, useState } from 'react'

import { StopIcon } from '../../components/icons'
import type { ClassifyEstimate } from '../../../../shared/orchestration'
import type { Classification } from './api'
import { dismissOutcome, startClassify, stopClassify, useClassifyRun } from './classifyRun'

interface Props {
  portfolioId: string
  counts: Record<Classification, number>
  onConfirmAll: () => void
  /** A run ended: reload the products. */
  onFinished: () => void
}

function usd(n: number): string {
  return n < 0.01 ? '< $0.01' : `$${n.toFixed(n < 1 ? 2 : 1)}`
}

export default function ClassifyBar({ portfolioId, counts, onConfirmAll, onFinished }: Props): JSX.Element {
  const run = useClassifyRun()
  const mine = run.portfolioId === portfolioId
  const busy = run.running && mine
  const [estimate, setEstimate] = useState<ClassifyEstimate | null>(null)

  useEffect(() => {
    let live = true
    if (!counts.pending || run.running) {
      setEstimate(null)
      return
    }
    void window.prism.orchestration.estimateClassify(portfolioId).then((e) => {
      if (live) setEstimate(e)
    })
    return () => {
      live = false
    }
  }, [portfolioId, counts.pending, run.running])

  useEffect(() => {
    if (mine && run.finished) onFinished()
    // Only a run ending is news; the callback changes with every render of the parent.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run.finished])

  const cost = estimate?.usd
    ? estimate.usd.high - estimate.usd.low < 0.01
      ? usd(estimate.usd.high)
      : `${usd(estimate.usd.low)}–${usd(estimate.usd.high)}`
    : null

  return (
    <div className="orch-classify">
      <div className="orch-counts" aria-label="Classification">
        <span className="orch-state pending">{counts.pending} without a family</span>
        <span className="orch-state proposed">{counts.proposed} proposed</span>
        <span className="orch-state confirmed">{counts.confirmed} confirmed</span>
        {counts.unclassifiable ? (
          <span className="orch-state unclassifiable">{counts.unclassifiable} unclassifiable</span>
        ) : null}
      </div>
      <span className="spacer" />
      {busy ? (
        <>
          <span className="orch-progress" role="status">
            Classifying… {run.progress ? `${run.progress.done} of ${run.progress.total}` : ''}
          </span>
          <button className="btn sm ico-label" onClick={stopClassify}>
            <StopIcon /> Stop
          </button>
        </>
      ) : (
        <>
          {counts.proposed ? (
            <button
              className="btn sm"
              onClick={onConfirmAll}
              title="Accept every proposed family as it stands"
            >
              Confirm all proposals
            </button>
          ) : null}
          {counts.pending ? (
            <button
              className="btn sm primary"
              disabled={run.running || !estimate || !!estimate.error}
              title={
                estimate?.error ??
                (run.running
                  ? 'Another portfolio is being classified.'
                  : 'A model proposes a family for each product.')
              }
              onClick={() => void startClassify(portfolioId)}
            >
              Propose families for {counts.pending}
              {estimate && !estimate.error
                ? ` · ${estimate.modelLabel}${cost ? ` · about ${cost}` : ''}`
                : ''}
            </button>
          ) : null}
        </>
      )}
      {mine && run.outcome && !run.running ? (
        <div className="wb-note orch-outcome" onClick={dismissOutcome}>
          {run.outcome}
        </div>
      ) : null}
    </div>
  )
}
