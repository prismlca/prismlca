/**
 * The portfolio's batch run in one line above the products: the one working now, else the latest paused
 * one (its products wait for it), else the latest. It says where the run stands (state, products finished,
 * money spent), pauses it and resumes it, and opens the run board (the Runs tab) for everything else —
 * there a run whose pilots are built is released.
 */
import { RUN_STATE_LABEL, TASK_STATE, usd, waitsForRelease } from './runApi'
import { useRunBoard } from './useRunBoard'

interface Props {
  portfolioId: string
  /** Bumped when a run was started from the page, so the strip shows it at once. */
  rev: number
  /** The run changed: products may have a model now. */
  onChanged: () => void
  /** Open the Runs tab. */
  onOpenBoard: () => void
}

export default function RunStrip({ portfolioId, rev, onChanged, onOpenBoard }: Props): JSX.Element | null {
  const { run, active, live, busy, error, setError, act } = useRunBoard(portfolioId, { rev, onChanged })
  if (!run) return null

  const working = run.id === active
  const finished = run.tasks.filter((t) => t.state === 'finished').length
  const attention = run.tasks.filter((t) => TASK_STATE[t.state]?.tone === 'warn').length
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
          {finished} of {run.tasks.length} finished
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
            onClick={() => void act(() => window.prism.orchestration.resumeRun(run.id))}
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
    </div>
  )
}
