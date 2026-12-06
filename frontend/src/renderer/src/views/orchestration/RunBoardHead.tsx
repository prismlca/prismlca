/**
 * The head of the run board: which run, where it stands, what it has spent against its budget and holds
 * back now, and its operations — Pause, Stop now and Cancel remaining while it works, Resume and Cancel
 * remaining while it waits. A run that waits for its pilots' release goes on by the release below, not by
 * Resume.
 */
import { StopIcon } from '../../components/icons'
import type { RunLive } from '../../../../shared/orchestration'
import {
  pauseReason,
  RUN_STATE_LABEL,
  TASK_STATE,
  usd,
  waitsForRelease,
  type RunDetail,
  type RunSummary
} from './runApi'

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
  const finished = run.tasks.filter((t) => t.state === 'finished').length
  const attention = run.tasks.filter((t) => TASK_STATE[t.state]?.tone === 'warn').length
  const budget = live?.budget.usd ?? run.limits?.budget_usd ?? 0
  const spent = live?.budget.spent ?? run.spent_usd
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
    <div className="orch-board-head">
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
                {new Date(r.created_at).toLocaleString()}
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
      <div className="orch-board-figures">
        <span className="orch-progress">
          {finished} of {run.tasks.length} finished{attention ? ` · ${attention} need you` : ''}
        </span>
        <span className="orch-board-money" aria-label="Run cost">
          {usd(spent)} {budget ? `of ${usd(budget)}` : 'spent'}
          {live && budget ? ` · ${usd(live.budget.heldBack)} held back` : ''}
          {live && budget ? ` · at most ${usd(live.workers.now * live.budget.surcharge)} over` : ''}
        </span>
        {live ? (
          <span className="orch-board-workers">
            {live.workers.now < live.workers.started
              ? `${live.workers.now} of ${live.workers.started} at a time (the provider was overloaded)`
              : `${live.workers.started} at a time`}
            {live.providerPauseMs > 0
              ? ` · requests wait ${Math.ceil(live.providerPauseMs / 1000)} s for the provider`
              : ''}
          </span>
        ) : null}
      </div>
      {why ? <div className="orch-run-note">{why}</div> : null}
    </div>
  )
}
