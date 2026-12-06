/**
 * The window's handle on batch runs: start one for chosen products, stop it, resume it, and ask which
 * one works now. The run itself is scheduler.ts; this module checks what has to hold before one starts
 * and passes the scheduler what it needs from the app.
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
import type { RunStart } from '../../shared/orchestration'
import { CoreError, call } from './coreCalls'
import { runs } from './runRecords'
import { OFF } from './runs'
import { activeRunId, startRun, stopRun, type SchedulerDeps } from './scheduler'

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
    recordUsage,
    getSkills,
    notify: (runId) => deps.getWindow()?.webContents.send('orchestration:run-changed', runId)
  }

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

  /** Stop: the working run pauses where it is; a run nobody works on is marked interrupted. */
  ipcMain.handle('orchestration:run:stop', async (_e, runId: string): Promise<{ error?: string }> => {
    try {
      if (!(await stopRun(runId)))
        await runs.setState(deps.apiRequest, runId, 'interrupted', 'Stopped by you.')
      return {}
    } catch (e) {
      return { error: message(e) }
    }
  })

  ipcMain.handle('orchestration:run:active', () => activeRunId())

  return {
    // The records must not say "running" for work no process does any more. Local and harmless while
    // the mode is off, so it runs either way.
    onBackendReady: async () => {
      await runs.sweep(deps.apiRequest).catch(() => undefined)
    }
  }
}
