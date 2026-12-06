/**
 * What the run board and the run strip read: the portfolio's runs, the one shown (the working one, else
 * the latest paused one, else the latest — or the one chosen), its health, and what the working run holds
 * now. Reloaded when the main process reports a change of the run (`onRunChanged`, at every step of a
 * product) and, while one works, every few seconds — the clock of a product's step and the provider's
 * pause move without an event.
 */
import { useCallback, useEffect, useState } from 'react'

import type { RunLive } from '../../../../shared/orchestration'
import { runApi, type RunDetail, type RunHealth, type RunSummary } from './runApi'

const POLL_MS = 3000

export interface RunBoard {
  runs: RunSummary[]
  run: RunDetail | null
  /** The run this process works on, whichever portfolio it belongs to. */
  active: string | null
  /** What the shown run holds now, while it works. */
  live: RunLive | null
  health: RunHealth | null
  error: string | null
  setError: (e: string | null) => void
  choose: (runId: string | null) => void
  reload: () => Promise<void>
  /** Run one of the run's operations, then read the run again; its error is shown. */
  act: (fn: () => Promise<{ error?: string }>) => Promise<void>
  busy: boolean
}

export function useRunBoard(
  portfolioId: string,
  opts: { rev?: number; withHealth?: boolean; onChanged?: () => void } = {}
): RunBoard {
  const { rev = 0, withHealth = false, onChanged } = opts
  const [runs, setRuns] = useState<RunSummary[]>([])
  const [run, setRun] = useState<RunDetail | null>(null)
  const [chosen, setChosen] = useState<string | null>(null)
  const [active, setActive] = useState<string | null>(null)
  const [live, setLive] = useState<RunLive | null>(null)
  const [health, setHealth] = useState<RunHealth | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const reload = useCallback(async (): Promise<void> => {
    try {
      const working = await window.prism.orchestration.activeRun()
      const { runs } = await runApi.list(portfolioId)
      const pick =
        runs.find((r) => r.id === chosen) ??
        runs.find((r) => r.id === working) ??
        runs.find((r) => r.state === 'interrupted') ??
        runs[0]
      const detail = pick ? await runApi.get(pick.id) : null
      const now = detail && detail.id === working ? await window.prism.orchestration.liveRun() : null
      setActive(working)
      setRuns(runs)
      setRun(detail)
      setLive(now && now.runId === detail?.id ? now : null)
      setHealth(detail && withHealth ? await runApi.health(detail.id).catch(() => null) : null)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }, [portfolioId, chosen, withHealth])

  // A run started from the page, or another portfolio, shows the run that matters now, not the one chosen.
  useEffect(() => setChosen(null), [rev, portfolioId])

  useEffect(() => {
    void reload()
  }, [reload, rev])

  useEffect(() => {
    const off = window.prism.orchestration.onRunChanged(() => {
      void reload()
      onChanged?.()
    })
    return () => {
      off()
    }
    // The callback changes with every render of the parent; the subscription follows the run shown.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reload])

  const working = !!run && run.id === active
  useEffect(() => {
    if (!working) return
    const t = setInterval(() => void reload(), POLL_MS)
    return () => clearInterval(t)
  }, [working, reload])

  const act = useCallback(
    async (fn: () => Promise<{ error?: string }>): Promise<void> => {
      setBusy(true)
      setError(null)
      try {
        const out = await fn()
        if (out.error) setError(out.error)
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e))
      } finally {
        setBusy(false)
        await reload()
      }
    },
    [reload]
  )

  return { runs, run, active, live, health, error, setError, choose: setChosen, reload, act, busy }
}
