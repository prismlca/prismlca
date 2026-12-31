/**
 * The window's handle on batch runs: say what one would hold back and which products it builds first,
 * start it for chosen products, pause, stop, cancel or resume it, show its pilots with what the followers
 * would cost and release them, take one of its products over, and ask how the working one stands now. The
 * run itself is scheduler.ts and batchRun.ts; this module checks what has to hold before one starts and
 * passes the scheduler what it needs from the app.
 *
 * Nothing starts while the mode is switched off, and nothing resumes by itself: after a restart the
 * records of a run that was working say `interrupted` (the sweep at backend start), and only a click
 * on Resume sends anything to a provider again.
 */
import { ipcMain } from 'electron'

import { getModels } from '../ai/models'
import { getActiveProvider } from '../ai/providers/state'
import type { Skill } from '../ai/systemPrompt'
import type { RunHost } from '../ai/runHost'
import { recordUsage } from '../ai/usage'
import type { AiIpcDeps } from '../ipc/shared'
import { getSettings } from '../settings'
import { PROVIDER_CAPS } from '../../shared/providerCaps'
import type {
  PilotChoice,
  PilotSummary,
  ReleaseDecision,
  RunForecast,
  RunLeft,
  RunLive,
  RunPreview,
  RunShown,
  RunStart
} from '../../shared/orchestration'
import { pilots } from './consistencyRecords'
import { CoreError, call } from './coreCalls'
import { DEFAULT_CAP_USD, followerCap, previewOf } from './costs'
import { forecast, type Priced } from './forecast'
import { runs, tasks, type Profile } from './runRecords'
import { workerModel } from './taskWork'
import { registerKnowledgeSortingIpc } from './knowledgeSortingIpc'
import { registerPrecheckIpc } from './precheck'
import { registerVersionIpc } from './versionIpc'
import { registerWorkOrderIpc } from './workOrderIpc'
import { registerReferenceIpc, researchPreview } from './referenceIpc'
import { OFF } from './runs'
import {
  activeRunId,
  cancelRun,
  liveRun,
  pauseRun,
  startRun,
  releaseInRun,
  stopRun,
  retryInRun,
  takeOverTask,
  type SchedulerDeps
} from './scheduler'

/** The most products one batch run takes (the backend refuses more); a larger selection is refused whole, never cut. */
const MAX_RUN_PRODUCTS = 5000
const TOO_MANY = (n: number): string =>
  `A batch run takes at most ${MAX_RUN_PRODUCTS.toLocaleString('en')} products; ${n.toLocaleString('en')} are selected. ` +
  'Select fewer, e.g. one family at a time.'

const NONE_LEFT =
  'None of the selected products can be built now: their models are ready for review or accepted, a batch run that ' +
  'has not ended holds them, or a person has to move them to another family first.'

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

/** Task states a cancel ends (backend runs.py `_cancel_waiting`): what a run had left to build. */
const LEFT = ['queued', 'interrupted', 'waiting_for_decision']

/** The pilots a person chose, as the window sent them; the backend checks them against the run. */
const chosenPilots = (v: unknown): PilotChoice[] =>
  (Array.isArray(v) ? v : []).flatMap((c: Partial<PilotChoice> | null) =>
    typeof c?.family === 'string' && Array.isArray(c.product_ids)
      ? [{ family: c.family, product_ids: c.product_ids.filter((p) => typeof p === 'string') }]
      : []
  )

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

/** A model's list prices where this computer keeps them; nothing from the network. */
function listPrice(id: string): Priced {
  const m = getModels().find((x) => x.id === id)
  return m?.pricing && PROVIDER_CAPS[m.provider ?? 'openrouter'].pricing === 'list' ? m : null
}

/** A decision as the window sent it, in the form the backend takes: sent back, or released or left out. */
function cleanDecision(d: ReleaseDecision): ReleaseDecision {
  const family = typeof d?.family === 'string' ? d.family : null
  if (Array.isArray(d?.revise))
    return {
      family,
      revise: d.revise.map((p) => ({
        task_id: String(p?.task_id ?? ''),
        note: String(p?.note ?? '').slice(0, 2000)
      }))
    }
  return {
    family,
    release: d?.release !== false,
    playbook: typeof d?.playbook === 'string' ? d.playbook.slice(0, 2000) : ''
  }
}

/** The run's pilots, and what its followers would cost under the run's profile. */
async function pilotView(
  api: AiIpcDeps['apiRequest'],
  runId: string
): Promise<{ summary: PilotSummary; forecast: RunForecast }> {
  const summary = await pilots.summary(api, runId)
  const run = await runs.get(api, runId)
  return {
    // The requests serve the forecast; the window has no use for them.
    summary: {
      ...summary,
      families: summary.families.map((f) => ({
        ...f,
        pilots: f.pilots.map(({ main_requests: _, ...p }) => p)
      }))
    },
    forecast: forecast({
      summary,
      // The run's own profile, as its workers read it; the provider is the one the release resumes under.
      followerModel: workerModel({ roles: summary.roles ?? {} } as Profile, getActiveProvider(), 'follower'),
      priceOf: listPrice,
      pilotCapUsd: run.limits?.cap_usd || DEFAULT_CAP_USD,
      followerCapUsd: run.limits?.follower_cap_usd || run.limits?.cap_usd || DEFAULT_CAP_USD,
      budgetUsd: run.limits?.budget_usd ?? 0
    })
  }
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
  // A work order's run is a batch run too: started through the same scheduler.
  registerWorkOrderIpc(deps, scheduler)
  registerPrecheckIpc(deps)
  registerKnowledgeSortingIpc(deps)
  registerVersionIpc(deps)
  registerReferenceIpc(deps, (portfolioId) =>
    deps.getWindow()?.webContents.send('orchestration:references-changed', portfolioId)
  )

  ipcMain.handle(
    'orchestration:run:preview',
    async (_e, portfolioId: string, productIds: string[], chosen?: PilotChoice[]): Promise<RunPreview> => {
      const ids = Array.isArray(productIds) ? productIds.filter((p) => typeof p === 'string') : []
      const n = ids.length
      if (n > MAX_RUN_PRODUCTS) return { ...previewOf({}, n, 0, 0), error: TOO_MANY(n) }
      try {
        const profile = await call<{
          body?: Profile & { concurrency?: number; reference_research?: boolean }
        }>(
          deps.apiRequest,
          'GET',
          `/api/v1/orchestration/portfolios/${encodeURIComponent(portfolioId)}/profile`
        )
        const costs = await runs.list(deps.apiRequest, portfolioId)
        const body = profile.body ?? {}
        const plan = n ? await pilots.plan(deps.apiRequest, portfolioId, ids, chosenPilots(chosen)) : null
        const leftOut = plan?.left_out ?? 0
        if (n && leftOut >= n) return { ...previewOf(body, n, 0, 0), error: NONE_LEFT }
        const follower = followerCap(body)
        // The families its pilots build, researched first where the profile asks for it (referencePhase.ts).
        const families = [
          ...new Set((plan?.pilots ?? []).map((p) => p.family).filter((f): f is string => !!f))
        ]
        const research =
          body.reference_research && families.length
            ? await researchPreview(deps.apiRequest, portfolioId, families)
            : undefined
        return {
          ...previewOf(body, n - leftOut, costs.dearest_request_usd ?? 0, costs.ledger_requests ?? 0),
          ...(plan
            ? {
                pilots: plan.pilots,
                followers: plan.followers,
                pilotRelease: plan.pilot_release,
                families: plan.families,
                maxPilots: plan.max_pilots,
                leftOut
              }
            : {}),
          ...(research ? { research } : {}),
          followerCapUsd: follower.usd,
          followerCapSource: follower.source
        }
      } catch (e) {
        return { ...previewOf({}, n, 0, 0), error: e instanceof CoreError ? e.message : message(e) }
      }
    }
  )

  ipcMain.handle(
    'orchestration:run:start',
    async (
      _e,
      portfolioId: string,
      productIds: string[],
      chosen?: PilotChoice[],
      shown?: RunShown
    ): Promise<RunStart> => {
      if (!getSettings().orchestrationEnabled) return { error: OFF }
      const ids = Array.isArray(productIds) ? productIds.filter((p) => typeof p === 'string') : []
      if (!ids.length) return { error: 'Choose the products to build models for.' }
      if (ids.length > MAX_RUN_PRODUCTS) return { error: TOO_MANY(ids.length) }
      try {
        const profile = await call<{ body?: Parameters<typeof unready>[0] }>(
          deps.apiRequest,
          'GET',
          `/api/v1/orchestration/portfolios/${encodeURIComponent(portfolioId)}/profile`
        )
        const missing = unready(profile.body ?? null) ?? (await emptyFamily(deps.apiRequest, profile.body))
        if (missing) return { error: missing }
        const created = await runs.create(deps.apiRequest, portfolioId, ids, chosenPilots(chosen), shown)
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

  /** Cancel what a waiting run has left, for a new run over those products: one built against the profile and
   *  rules as they are now. Answers the products it had left; the window asks for the new run's start. */
  ipcMain.handle('orchestration:run:cancel-for-new', async (_e, runId: string): Promise<RunLeft> => {
    if (!getSettings().orchestrationEnabled) return { error: OFF }
    if (activeRunId() === runId) return { error: 'The run is working: pause it first.' }
    try {
      const run = await runs.get(deps.apiRequest, runId)
      // What the cancel takes (backend runs.py `_cancel_waiting`); one that needs a person stays as it is.
      const left = run.tasks.filter((t) => LEFT.includes(t.state)).map((t) => t.product_id)
      await runs.setState(deps.apiRequest, runId, 'cancelled')
      return { productIds: left }
    } catch (e) {
      return { error: e instanceof CoreError ? e.message : message(e) }
    }
  })

  /** The pilots of a run waiting for their release, and what the followers would cost. */
  ipcMain.handle('orchestration:run:pilots', async (_e, runId: string) => {
    try {
      return await pilotView(deps.apiRequest, runId)
    } catch (e) {
      return { error: e instanceof CoreError ? e.message : message(e) }
    }
  })

  /** Release or leave out the families a person decided on, or send their pilots back for revision. A run that only
   *  waited for this goes on; one that works takes their products by itself, and one paused for another reason stays
   *  paused. */
  ipcMain.handle(
    'orchestration:run:release',
    async (_e, runId: string, decisions: ReleaseDecision[]): Promise<RunStart> => {
      if (!getSettings().orchestrationEnabled) return { error: OFF }
      try {
        const clean = (Array.isArray(decisions) ? decisions : []).map(cleanDecision)
        const out =
          (await releaseInRun(runId, clean)) ?? (await pilots.release(deps.apiRequest, runId, clean))
        if (out.state !== 'running' || activeRunId() === runId) return { runId }
        const refused = await startRun(scheduler, runId)
        if (refused) {
          await runs.setState(deps.apiRequest, runId, 'interrupted', refused).catch(() => undefined)
          return { runId, error: refused }
        }
        return { runId }
      } catch (e) {
        return { runId, error: e instanceof CoreError ? e.message : message(e) }
      }
    }
  )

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

  /** Try a product again that stopped before a worker began on it. A paused run takes it with its Resume. */
  ipcMain.handle(
    'orchestration:run:retry-task',
    answer(async (runId: string, taskId: string) => {
      if (!(await retryInRun(runId, taskId))) await tasks.retry(deps.apiRequest, taskId)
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
