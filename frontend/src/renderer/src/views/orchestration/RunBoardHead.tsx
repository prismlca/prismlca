/**
 * The head of the run board: which run, where it stands, its figures (RunFigures) and why it waits, and its
 * operations — Pause, Stop now and Cancel remaining while it works, Resume and Cancel remaining while it
 * waits. A run that waits for its pilots' release goes on by the release below, not by Resume.
 */
import { StopIcon } from '../../components/icons'
import type { RunLive } from '../../../../shared/orchestration'
import { localTime } from './api'
import RunFigures from './RunFigures'
import { pauseReason, RUN_STATE_LABEL, waitsForRelease, type RunDetail, type RunSummary } from './runApi'

const PHASE_LABEL: Record<RunLive['phase'], string> = {
  working: 'Working',
  pausing: 'Pausing',
  stopping: 'Stopping',
  cancelling: 'Cancelling the rest'
}

interface Props {
  run: RunDetail
  runs: RunSummary[]
  active: string | null
  live: RunLive | null
  busy: boolean
  onChoose: (runId: string) => void
  onPause: () => void
  onStopNow: () => void
  onCancel: () => void
  onResume: () => void
}

export default function RunBoardHead(p: Props): JSX.Element {
  const { run, live } = p
  const working = run.id === p.active
  const state = working ? PHASE_LABEL[live?.phase ?? 'working'] : RUN_STATE_LABEL[run.state]
  const why =
    working && live?.why
      ? live.why
      : !working && run.state === 'interrupted' && run.pause_rule
        ? pauseReason(run.pause_rule, run.note)
        : !working
          ? run.note
          : null

  return (
    <div className="orch-card orch-board-head">
      <div className="orch-run-head">
        {p.runs.length > 1 ? (
          <select
            className="orch-select orch-run-pick"
            aria-label="Batch run shown"
            value={run.id}
            onChange={(e) => p.onChoose(e.target.value)}
          >
            {p.runs.map((r) => (
              <option key={r.id} value={r.id}>
                {r.title} · {r.id === p.active ? RUN_STATE_LABEL.running : RUN_STATE_LABEL[r.state]} ·{' '}
                {localTime(r.created_at)}
              </option>
            ))}
          </select>
        ) : (
          <b className="orch-run-title" title={run.title}>
            {run.title}
          </b>
        )}
        <span className={`orch-run-state ${working ? 'running' : run.state}`}>{state}</span>
        <span className="spacer" />
        {working ? (
          <>
            <button
              className="btn sm"
              aria-label="Pause batch run"
              disabled={p.busy || live?.phase !== 'working'}
              title="Start no further product; the ones being built finish their attempt and checks, then the run waits for Resume"
              onClick={p.onPause}
            >
              Pause
            </button>
            <button
              className="btn sm ico-label"
              aria-label="Stop batch run now"
              disabled={p.busy || live?.phase === 'stopping'}
              title="Stop every product being built where it is; Resume carries on from there"
              onClick={p.onStopNow}
            >
              <StopIcon /> Stop now
            </button>
          </>
        ) : run.state === 'interrupted' && !waitsForRelease(run) ? (
          <button
            className="btn sm primary"
            aria-label="Resume batch run"
            disabled={p.busy || !!p.active}
            title={p.active ? 'Another batch run is working.' : 'Carry on with the products not finished yet'}
            onClick={p.onResume}
          >
            Resume
          </button>
        ) : null}
        {(working && live?.phase !== 'cancelling') || run.state === 'interrupted' ? (
          <button
            className="btn sm"
            aria-label="Cancel the rest of the batch run"
            disabled={p.busy}
            title="Products still waiting are cancelled; the ones being built finish their attempt"
            onClick={p.onCancel}
          >
            Cancel remaining
          </button>
        ) : null}
      </div>
      <RunFigures run={run} live={live} />
      {why ? <div className="orch-board-note">{why}</div> : null}
    </div>
  )
}
