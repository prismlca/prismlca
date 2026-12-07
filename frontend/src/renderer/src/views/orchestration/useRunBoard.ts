/**
 * What the run board and the run strip read: the portfolio's runs, the one shown (the working one, else
 * the latest paused one, else the latest — or the one chosen), its health, and what the working run holds
 * now. Reloaded when the main process reports a change of the run (`onRunChanged`, at every step of a
 * product) and, while one works, every few seconds — the clock of a product's step and the provider's
 * pause move without an event.
 */
import { useCallback, useEffect, useRef, useState } from 'react'

import type { RunLive } from '../../../../shared/orchestration'
import { runApi, type RunDetail, type RunHealth, type RunSummary } from './runApi'

const POLL_MS = 3000
/** At most one `onChanged` per this long: with many workers a run reports a step every fraction of a second, and
 * what listens (the product table, the scores) reads a page each time. */
const CHANGED_MS = 2000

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

  // One read at a time: an event that arrives while the run is read asks for one more read after it, however
  // many arrive — reads never pile up behind a busy backend.
  const reading = useRef<Promise<void> | null>(null)
  const again = useRef(false)

  const readOnce = useCallback(async (): Promise<void> => {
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

  // The read one more round repeats is the latest: a run or portfolio chosen while a read was under way asks for
  // that round, and it must read what is chosen now, not what was chosen when the first read began.
  const latestRead = useRef(readOnce)
  useEffect(() => {
    latestRead.current = readOnce
  }, [readOnce])

  const reload = useCallback(async (): Promise<void> => {
    if (reading.current) {
      again.current = true
      return reading.current
    }
    const run = async (): Promise<void> => {
      do {
        again.current = false
        await latestRead.current()
      } while (again.current)
    }
    reading.current = run().finally(() => {
      reading.current = null
    })
    return reading.current
  }, [])

  // A run started from the page, or another portfolio, shows the run that matters now, not the one chosen.
  useEffect(() => setChosen(null), [rev, portfolioId])

  useEffect(() => {
    void reload()
  }, [reload, readOnce, rev])

  // The parent's callback changes with every render; the subscription follows the run shown, and calls the
  // callback of the latest render.
  const changed = useRef(onChanged)
  useEffect(() => {
    changed.current = onChanged
  }, [onChanged])
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | null = null
    let last = 0
    const tell = (): void => {
      timer = null
      last = Date.now()
      changed.current?.()
    }
    const off = window.prism.orchestration.onRunChanged(() => {
      void reload()
      if (timer) return
      const wait = Math.max(0, last + CHANGED_MS - Date.now())
      timer = setTimeout(tell, wait)
    })
    return () => {
      off()
      if (timer) clearTimeout(timer)
    }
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
