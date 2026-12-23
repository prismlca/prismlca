/**
 * The pilots of the run on the board, read once for both of its cards: the families that wait for you
 * (PilotRelease) and those the run released itself (AutoReleased). They are read again when the run changes hands
 * or a family is released, held or decided — not at every step of a run that works, since the reading scores the
 * whole portfolio.
 */
import { useEffect, useState } from 'react'

import type { PilotSummary, ReleaseDecision, RunForecast } from '../../../../shared/orchestration'
import AutoReleased from './AutoReleased'
import PilotRelease from './PilotRelease'
import { waitsForRelease, type RunDetail } from './runApi'

interface Props {
  portfolioId: string
  run: RunDetail
  working: boolean
  busy: boolean
  /** Another run works: this one cannot go on now. */
  blocked: boolean
  onOpen: (database: string, chatId: string) => void
  onRelease: (decisions: ReleaseDecision[]) => void
}

/** Whether the board has something to show of the run's pilots. */
export const showsPilots = (run: RunDetail, working: boolean): boolean =>
  (!working && waitsForRelease(run)) || !!run.pilots?.auto || !!run.pilots?.held

export default function RunPilots(p: Props): JSX.Element | null {
  const { run } = p
  const [view, setView] = useState<{ summary: PilotSummary; forecast: RunForecast } | null>(null)
  const [error, setError] = useState<string | null>(null)
  const waits = !p.working && waitsForRelease(run)
  const automatic = run.pilots?.automatic === true
  const rev = p.working
    ? `${run.pilots?.released}|${run.pilots?.held}|${run.counts.cancelled ?? 0}`
    : `${run.state}|${run.updated_at}`

  useEffect(() => {
    let live = true
    void window.prism.orchestration.runPilots(run.id).then((out) => {
      if (!live) return
      if ('error' in out) return setError(out.error)
      setError(null)
      setView(out)
    })
    return () => {
      live = false
    }
  }, [run.id, rev])

  if (error) return <div className="wb-error">{error}</div>
  if (!view) return null
  const ended = run.state === 'done' || run.state === 'cancelled'
  return (
    <>
      {waits || (!ended && (automatic || !!run.pilots?.held)) ? (
        <PilotRelease
          portfolioId={p.portfolioId}
          view={view}
          automatic={automatic}
          goesOn={waits}
          busy={p.busy}
          blocked={p.blocked}
          onOpen={p.onOpen}
          onRelease={p.onRelease}
        />
      ) : null}
      <AutoReleased families={view.summary.families} onOpen={p.onOpen} />
    </>
  )
}
