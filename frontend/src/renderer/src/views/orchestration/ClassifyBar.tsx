/**
 * Where classification stands, and the run that proposes families for the products that have none.
 * The run costs money, so the button says how much before it is pressed; it starts only on that click
 * and can be stopped, keeping what was already answered.
 */
import { useEffect, useState } from 'react'

import { StopIcon } from '../../components/icons'
import { useAppSettings } from '../../lib/appSettings'
import type { ClassifyEstimate } from '../../../../shared/orchestration'
import type { Classification } from './api'
import { dismissOutcome, startClassify, stopClassify, useClassifyRun } from './classifyRun'
import { estimateSuffix } from './estimateText'

interface Props {
  portfolioId: string
  counts: Record<Classification, number>
  onConfirmAll: () => void
  /** A run ended: reload the products. */
  onFinished: () => void
}

export default function ClassifyBar({
  portfolioId,
  counts,
  onConfirmAll,
  onFinished
}: Props): JSX.Element | null {
  const run = useClassifyRun()
  const mine = run.portfolioId === portfolioId
  const busy = run.running && mine
  const [estimate, setEstimate] = useState<ClassifyEstimate | null>(null)
  // Both decide which model proposes (main orchestration/classifyModel.ts), and Settings opens over this page.
  const { provider, matchModel } = useAppSettings()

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
  }, [portfolioId, counts.pending, run.running, provider, matchModel])

  useEffect(() => {
    if (mine && run.finished) onFinished()
    // Only a run ending is news; the callback changes with every render of the parent.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run.finished])

  // Every family is confirmed: nothing to say or to do here, the tree beside it shows them.
  const settled = !counts.pending && !counts.proposed && !counts.unclassifiable
  if (settled && !busy && !(mine && run.outcome)) return null
  return (
    <div className="orch-classify">
      <div className="orch-counts" aria-label="Classification">
        {counts.pending ? (
          <span className="orch-state pending">{counts.pending} without a family</span>
        ) : null}
        {counts.proposed ? (
          <span
            className="orch-state proposed"
            title="Families the model proposed. They are in use as they stand: runs, pilots and knowledge go by them. Confirming them is optional."
          >
            {counts.proposed} proposed
          </span>
        ) : null}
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
              title="Mark every proposal in this portfolio as confirmed. Runs use proposed families either way."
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
              {estimate && !estimate.error ? estimateSuffix(estimate.modelLabel, estimate.usd) : ''}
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
