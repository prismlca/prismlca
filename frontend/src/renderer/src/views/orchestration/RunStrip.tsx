/**
 * The portfolio's batch run: the one working now, else the latest paused one (its products wait for it),
 * else the latest; any other run of the portfolio can be chosen from the list. It says where the run stands
 * (state, products finished, money spent), lets you pause it and resume it, and lists its products with
 * what each is doing. The run works in the main process; this strip only reads its records, refreshed
 * when the run reports a change and every few seconds while it works.
 */
import { useCallback, useEffect, useState } from 'react'

import { StopIcon } from '../../components/icons'
import {
  MODEL_STATE_LABEL,
  RUN_STATE_LABEL,
  TASK_STATE,
  runApi,
  usd,
  type RunDetail,
  type RunSummary
} from './runApi'

const POLL_MS = 4000

interface Props {
  portfolioId: string
  /** Bumped when a run was started from the page, so the strip shows it at once. */
  rev: number
  /** The run changed: products may have a model now. */
  onChanged: () => void
}

export default function RunStrip({ portfolioId, rev, onChanged }: Props): JSX.Element | null {
  const [run, setRun] = useState<RunDetail | null>(null)
  const [runs, setRuns] = useState<RunSummary[]>([])
  const [chosen, setChosen] = useState<string | null>(null)
  const [active, setActive] = useState<string | null>(null)
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async (): Promise<void> => {
    try {
      const working = await window.prism.orchestration.activeRun()
      const { runs } = await runApi.list(portfolioId)
      const pick =
        runs.find((r) => r.id === chosen) ??
        runs.find((r) => r.id === working) ??
        runs.find((r) => r.state === 'interrupted') ??
        runs[0]
      setActive(working)
      setRuns(runs)
      setRun(pick ? await runApi.get(pick.id) : null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }, [portfolioId, chosen])

  // A run started from the page, or another portfolio, shows the run that matters now, not the one chosen.
  useEffect(() => setChosen(null), [rev, portfolioId])

  useEffect(() => {
    void load()
  }, [load, rev])

  useEffect(() => {
    const off = window.prism.orchestration.onRunChanged(() => {
      void load()
      onChanged()
    })
    return () => {
      off()
    }
    // The callback changes with every render of the parent; the subscription follows the portfolio.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [load])

  const working = !!run && run.id === active
  useEffect(() => {
    if (!working) return
    const t = setInterval(() => void load(), POLL_MS)
    return () => clearInterval(t)
  }, [working, load])

  if (!run) return null

  const finished = run.tasks.filter((t) => t.state === 'finished').length
  const attention = run.tasks.filter((t) => TASK_STATE[t.state]?.tone === 'warn').length

  const act = async (fn: () => Promise<{ error?: string }>): Promise<void> => {
    setBusy(true)
    setError(null)
    try {
      const out = await fn()
      if (out.error) setError(out.error)
    } finally {
      setBusy(false)
      await load()
    }
  }

  return (
    <div className="orch-run" role="region" aria-label="Batch run">
      <div className="orch-run-head">
        {runs.length > 1 ? (
          <select
            className="orch-select orch-run-pick"
            aria-label="Batch run shown"
            value={run.id}
            onChange={(e) => setChosen(e.target.value)}
          >
            {runs.map((r) => (
              <option key={r.id} value={r.id}>
                {r.title} · {r.id === active ? RUN_STATE_LABEL.running : RUN_STATE_LABEL[r.state]} ·{' '}
                {new Date(r.created_at).toLocaleString()}
              </option>
            ))}
          </select>
        ) : (
          <b className="orch-run-title" title={run.title}>
            {run.title}
          </b>
        )}
        <span className={`orch-run-state ${working ? 'running' : run.state}`}>
          {working ? RUN_STATE_LABEL.running : RUN_STATE_LABEL[run.state]}
        </span>
        <span className="orch-progress">
          {finished} of {run.tasks.length} finished
          {attention ? ` · ${attention} need you` : ''} · {usd(run.spent_usd)} spent
        </span>
        <span className="spacer" />
        {working ? (
          <button
            className="btn sm ico-label"
            aria-label="Stop batch run"
            disabled={busy}
            title="Pause the run: the product being built waits where it is, and Resume carries on"
            onClick={() => void act(() => window.prism.orchestration.stopRun(run.id))}
          >
            <StopIcon /> Stop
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
        <button className="link-btn" aria-expanded={open} onClick={() => setOpen((o) => !o)}>
          {open ? 'Hide products' : 'Show products'}
        </button>
      </div>
      {run.note && !working ? <div className="orch-run-note">{run.note}</div> : null}
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}
      {open ? (
        <table className="orch-table orch-run-tasks" aria-label="Products of the batch run">
          <thead>
            <tr>
              <th>Product</th>
              <th>State</th>
              <th>Model</th>
              <th className="orch-num">Attempts</th>
              <th className="orch-num">Cost</th>
              <th>Note</th>
            </tr>
          </thead>
          <tbody>
            {run.tasks.map((t) => {
              const s = TASK_STATE[t.state] ?? { label: t.state, tone: '' }
              return (
                <tr key={t.id}>
                  <td className="orch-name" title={t.product_name ?? ''}>
                    {t.product_name ?? <i>no name</i>}
                  </td>
                  <td>
                    <span className={`orch-task ${s.tone}`}>{s.label}</span>
                  </td>
                  <td title={t.database ?? ''}>
                    {t.database ?? ''}
                    {t.binding_state && MODEL_STATE_LABEL[t.binding_state] ? (
                      <span className="orch-chip">{MODEL_STATE_LABEL[t.binding_state]}</span>
                    ) : null}
                  </td>
                  <td className="orch-num">{t.attempts}</td>
                  <td className="orch-num">{usd(t.cost_usd)}</td>
                  <td className="orch-run-tasknote" title={t.note ?? ''}>
                    {t.note ?? ''}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      ) : null}
    </div>
  )
}
