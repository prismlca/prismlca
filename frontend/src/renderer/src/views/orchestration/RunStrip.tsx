/**
 * The portfolio's batch run in one line above the products: the one working now, else the latest paused
 * one (its products wait for it), else the latest. It says where the run stands (state, products finished,
 * money spent), pauses it and resumes it — asking first when the profile or rules changed since it started
 * (useGoOn) — and opens the run board (the Runs tab) for everything else: there a run whose pilots are built is
 * released.
 */
import ConfirmDialog from '../ConfirmDialog'
import { RUN_STATE_LABEL, runProgress, usd, waitsForRelease } from './runApi'
import { useGoOn } from './useGoOn'
import { useRunBoard } from './useRunBoard'

interface Props {
  portfolioId: string
  /** Bumped when a run was started from the page, so the strip shows it at once. */
  rev: number
  /** The run changed: products may have a model now. */
  onChanged: () => void
  /** Open the Runs tab. */
  onOpenBoard: () => void
  /** Ask for a new run over these products: those a run left when it was cancelled to build them anew. */
  onNewRun: (productIds: string[]) => void
}

export default function RunStrip({
  portfolioId,
  rev,
  onChanged,
  onOpenBoard,
  onNewRun
}: Props): JSX.Element | null {
  const { run, active, live, busy, error, setError, act } = useRunBoard(portfolioId, { rev, onChanged })
  const goOn = useGoOn(act, onNewRun)
  if (!run) return null

  const working = run.id === active
  const { finished, attention, total } = runProgress(run)
  const pausing = working && !!live && live.phase !== 'working'

  return (
    <div className="orch-run" role="region" aria-label="Batch run">
      <div className="orch-run-head">
        <b className="orch-run-title" title={run.title}>
          {run.title}
        </b>
        <span className={`orch-run-state ${working ? 'running' : run.state}`}>
          {pausing ? 'Pausing' : working ? RUN_STATE_LABEL.running : RUN_STATE_LABEL[run.state]}
        </span>
        <span className="orch-progress">
          {finished} of {total} finished
          {attention ? ` · ${attention} need you` : ''} · {usd(live?.budget.spent ?? run.spent_usd)} spent
        </span>
        <span className="spacer" />
        {working ? (
          <button
            className="btn sm"
            aria-label="Pause batch run"
            disabled={busy || pausing}
            title="Start no further product; the ones being built finish their attempt, then the run waits"
            onClick={() => void act(() => window.prism.orchestration.pauseRun(run.id))}
          >
            Pause
          </button>
        ) : waitsForRelease(run) ? (
          <button className="btn sm primary" aria-label="Review the pilots" onClick={onOpenBoard}>
            Review pilots
          </button>
        ) : run.state === 'interrupted' ? (
          <button
            className="btn sm primary"
            aria-label="Resume batch run"
            disabled={busy || !!active}
            title={active ? 'Another batch run is working.' : 'Carry on with the products not finished yet'}
            onClick={() => void goOn.ask(run, () => window.prism.orchestration.resumeRun(run.id))}
          >
            Resume
          </button>
        ) : null}
        <button className="link-btn" onClick={onOpenBoard}>
          Open run board
        </button>
      </div>
      {run.note && !working ? <div className="orch-run-note">{run.note}</div> : null}
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}
      {goOn.confirm ? <ConfirmDialog spec={goOn.confirm} onClose={goOn.close} /> : null}
    </div>
  )
}
