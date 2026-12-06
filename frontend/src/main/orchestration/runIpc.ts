/**
 * The window's handle on batch runs: say what one would hold back, start it for chosen products, pause,
 * stop, cancel or resume it, take one of its products over, and ask how the working one stands now. The
 * run itself is scheduler.ts and batchRun.ts; this module checks what has to hold before one starts and
 * passes the scheduler what it needs from the app.
 *
 * Nothing starts while the mode is switched off, and nothing resumes by itself: after a restart the
 * records of a run that was working say `interrupted` (the sweep at backend start), and only a click
 * on Resume sends anything to a provider again.
 */
import { ipcMain } from 'electron'

import type { Skill } from '../ai/systemPrompt'
import type { RunHost } from '../ai/runHost'
import { recordUsage } from '../ai/usage'
import type { AiIpcDeps } from '../ipc/shared'
import { getSettings } from '../settings'
import type { RunLive, RunPreview, RunStart } from '../../shared/orchestration'
import { CoreError, call } from './coreCalls'
import { previewOf } from './costs'
import { runs, tasks, type Profile } from './runRecords'
import { OFF } from './runs'
import {
  activeRunId,
  cancelRun,
  liveRun,
  pauseRun,
  startRun,
  stopRun,
  takeOverTask,
  type SchedulerDeps
} from './scheduler'

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

/** Why a profile cannot carry a run yet, or null. */
function unready(
  body: { methods?: unknown[]; method_family?: string; background?: { database?: string } } | null
): string | null {
  if (!body?.background?.database)
    return 'Choose the background database in the processing profile first: every model is built on it.'
  // A family with no indicator ticked stands for all of them (the briefing lists them).
  if (!body.methods?.length && !body.method_family)
    return 'Choose the methods in the processing profile first: the run checks that every model calculates them.'
  return null
}

/** A family left with no indicator ticked stands for all of its indicators; one that has none cannot. */
async function emptyFamily(
  api: AiIpcDeps['apiRequest'],
  body: Parameters<typeof unready>[0] | undefined
): Promise<string | null> {
  if (body?.methods?.length || !body?.method_family) return null
  const { families } = await call<{ families: { family: string; methods: unknown[] }[] }>(
    api,
    'GET',
    '/api/v1/lcia/families'
  )
  return families.find((f) => f.family === body.method_family)?.methods.length
    ? null
    : `The method family “${body.method_family}” has no indicators: choose another, or tick indicators, in the processing profile.`
}

export function registerRunIpc(deps: AiIpcDeps, host: RunHost): { onBackendReady: () => Promise<void> } {
  const getSkills = async (): Promise<Skill[]> => {
    const { status, body } = await deps.apiRequest('GET', '/api/v1/ai/skills?enabled=true')
    const list = status < 400 ? (body as { skills?: unknown } | null)?.skills : null
    return Array.isArray(list) ? (list as Skill[]) : []
  }
  const scheduler: SchedulerDeps = {
    apiRequest: deps.apiRequest,
    host,
    emit: (ev) => deps.getWindow()?.webContents.send('ai:event', ev),
    recordUsage: (m, u) => recordUsage(m, u),
    getSkills,
    notify: (runId) => deps.getWindow()?.webContents.send('orchestration:run-changed', runId)
  }

  ipcMain.handle(
    'orchestration:run:preview',
    async (_e, portfolioId: string, products: number): Promise<RunPreview> => {
      const n = Number.isFinite(products) ? Math.max(0, Math.floor(products)) : 0
      try {
        const profile = await call<{ body?: Profile & { concurrency?: number } }>(
          deps.apiRequest,
          'GET',
          `/api/v1/orchestration/portfolios/${encodeURIComponent(portfolioId)}/profile`
        )
        const costs = await runs.list(deps.apiRequest, portfolioId)
        return previewOf(profile.body ?? {}, n, costs.dearest_request_usd ?? 0, costs.ledger_requests ?? 0)
      } catch (e) {
        return { ...previewOf({}, n, 0, 0), error: e instanceof CoreError ? e.message : message(e) }
      }
    }
  )

  ipcMain.handle(
    'orchestration:run:start',
    async (_e, portfolioId: string, productIds: string[]): Promise<RunStart> => {
      if (!getSettings().orchestrationEnabled) return { error: OFF }
      const ids = Array.isArray(productIds)
        ? productIds.filter((p) => typeof p === 'string').slice(0, 5000)
        : []
      if (!ids.length) return { error: 'Choose the products to build models for.' }
      try {
        const profile = await call<{ body?: Parameters<typeof unready>[0] }>(
          deps.apiRequest,
          'GET',
          `/api/v1/orchestration/portfolios/${encodeURIComponent(portfolioId)}/profile`
        )
        const missing = unready(profile.body ?? null) ?? (await emptyFamily(deps.apiRequest, profile.body))
        if (missing) return { error: missing }
        const created = await runs.create(deps.apiRequest, portfolioId, ids)
        const runId = created.run.id
        const skipped = created.skipped.length
        const refused = await startRun(scheduler, runId)
        if (refused) {
          // Created but not started: it waits, interrupted, with the reason, for a Resume.
          await runs.setState(deps.apiRequest, runId, 'interrupted', refused).catch(() => undefined)
          return { runId, skipped, error: refused }
        }
        return { runId, skipped }
      } catch (e) {
        return { error: e instanceof CoreError ? e.message : message(e) }
      }
    }
  )

  ipcMain.handle('orchestration:run:resume', async (_e, runId: string): Promise<RunStart> => {
    if (!getSettings().orchestrationEnabled) return { error: OFF }
    try {
      await runs.setState(deps.apiRequest, runId, 'running')
      const refused = await startRun(scheduler, runId)
      if (refused) {
        await runs.setState(deps.apiRequest, runId, 'interrupted', refused).catch(() => undefined)
        return { runId, error: refused }
      }
      return { runId }
    } catch (e) {
      return { runId, error: message(e) }
    }
  })

  /** Answers with an error sentence instead of throwing across the bridge. */
  const answer =
    <A extends unknown[]>(fn: (...args: A) => Promise<unknown>) =>
    async (_e: unknown, ...args: A): Promise<{ error?: string }> => {
      try {
        const out = await fn(...args)
        return typeof out === 'string' ? { error: out } : {}
      } catch (e) {
        return { error: e instanceof CoreError ? e.message : message(e) }
      }
    }

  /** Stop now: every product in hand stops where it is; a run nobody works on is marked interrupted. */
  ipcMain.handle(
    'orchestration:run:stop',
    answer(async (runId: string) => {
      if (!(await stopRun(runId)))
        await runs.setState(deps.apiRequest, runId, 'interrupted', 'Stopped by you.', 'user')
    })
  )

  /** Pause: no new attempt, the ones in flight end. A run nobody works on is marked interrupted. */
  ipcMain.handle(
    'orchestration:run:pause',
    answer(async (runId: string) => {
      if (!pauseRun(runId))
        await runs.setState(deps.apiRequest, runId, 'interrupted', 'Paused by you.', 'user')
    })
  )

  /** Cancel remaining: what waits is cancelled; the products in hand end their attempt. */
  ipcMain.handle(
    'orchestration:run:cancel',
    answer(async (runId: string) => {
      if (!(await cancelRun(runId))) await runs.setState(deps.apiRequest, runId, 'cancelled')
    })
  )

  /** Take one product over: while the run works, it drains and hands the model over; otherwise the task
   *  simply ends as taken over. */
  ipcMain.handle(
    'orchestration:run:take-over',
    answer(async (runId: string, taskId: string) => {
      const out = await takeOverTask(runId, taskId)
      if (out === false) await tasks.takeOver(deps.apiRequest, taskId)
      return out
    })
  )

  ipcMain.handle('orchestration:run:active', () => activeRunId())
  ipcMain.handle('orchestration:run:live', (): RunLive | null => liveRun())

  return {
    // The records must not say "running" for work no process does any more. Local and harmless while
    // the mode is off, so it runs either way.
    onBackendReady: async () => {
      await runs.sweep(deps.apiRequest).catch(() => undefined)
    }
  }
}
