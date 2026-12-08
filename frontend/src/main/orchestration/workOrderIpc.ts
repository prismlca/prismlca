/**
 * The window's handle on work orders where the main process is needed: starting one (its run is a batch run
 * like any other, worked by scheduler.ts), starting the follow-up run of the targets a person answered,
 * putting a backup back through the core, and asking a model to propose a filter or a plan. The run that gives
 * outdated models back to review without a run (recomputeWork.ts) starts here too. Everything else
 * of a work order — the draft, the preview, the dry run, the answers — the window reads and writes through
 * the mode's own routes.
 *
 * A proposal is checked by the backend before the window sees it: the filter by a preview, the plan by its
 * validator. A refusal goes back to the model once with its sentence; what still fails is said as it is.
 */
import { randomUUID } from 'node:crypto'

import { ipcMain } from 'electron'

import type { CostSample } from '../ai/stream'
import { getActiveProvider } from '../ai/providers/state'
import { recordUsage } from '../ai/usage'
import { modelForActive, type AiIpcDeps } from '../ipc/shared'
import { getSettings } from '../settings'
import { defaultChatModelFor } from '../../shared/aiDefaults'
import type { FilterSuggestion, PlanSuggestion, RestoreOutcome, RunStart } from '../../shared/orchestration'
import { CoreError, call, restoreModel, type Transport } from './coreCalls'
import { backups } from './maintenanceRecords'
import { runs } from './runRecords'
import { OFF, track } from './runs'
import { startRun, type SchedulerDeps } from './scheduler'
import {
  SYSTEM_FILTER,
  SYSTEM_PLAN,
  ask,
  filterFrom,
  filterMessage,
  planFrom,
  planMessage,
  type Ask,
  type FilterField
} from './workOrderPrompts'

const R = '/api/v1/orchestration'
const enc = encodeURIComponent

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

/** The model that proposes filters and plans: the chat's, else the provider's default. A plan decides what
 *  is written into many models, so it is not the cheap matching model's to write. */
const proposer = (): string => modelForActive(getSettings().model) || defaultChatModelFor(getActiveProvider())

function asking(): { opts: Ask; done: () => void } {
  const controller = new AbortController()
  const untrack = track(controller)
  return {
    opts: {
      model: proposer(),
      signal: controller.signal,
      onCost: (id: string, sample: CostSample) => recordUsage(id, sample, 'modelling')
    },
    done: untrack
  }
}

/** Start the run a work order's backend call created; a run that cannot start waits with the reason. */
async function started(scheduler: SchedulerDeps, runId: string): Promise<RunStart> {
  const refused = await startRun(scheduler, runId)
  if (!refused) return { runId }
  await runs.setState(scheduler.apiRequest, runId, 'interrupted', refused).catch(() => undefined)
  return { runId, error: refused }
}

async function suggestFilter(
  api: Transport,
  portfolioId: string,
  description: string
): Promise<FilterSuggestion> {
  const { fields } = await call<{ fields: FilterField[] }>(api, 'GET', `${R}/filter`)
  const families =
    (
      await call<{ families?: Array<{ name?: string }> }>(
        api,
        'GET',
        `${R}/portfolios/${enc(portfolioId)}/families`
      ).catch(() => ({ families: [] }))
    ).families
      ?.map((f) => f.name ?? '')
      .filter(Boolean) ?? []
  const text = filterMessage(description, fields, families)
  const { opts, done } = asking()
  try {
    let reply = await ask(SYSTEM_FILTER, text, opts, 'work_order_filter')
    for (let round = 0; ; round++) {
      const got = filterFrom(reply)
      if ('none' in got) return got
      try {
        const preview = await call<{ count?: number; ids?: string[]; unknown?: unknown[] }>(
          api,
          'GET',
          `${R}/portfolios/${enc(portfolioId)}/selection?text=${enc(got.filter)}`
        )
        return { filter: got.filter, count: preview.count ?? preview.ids?.length ?? 0 }
      } catch (e) {
        if (round >= 1 || !(e instanceof CoreError)) return { filter: got.filter, note: message(e) }
        reply = await ask(SYSTEM_FILTER, text, opts, 'work_order_filter', {
          answer: reply,
          refusal: e.message
        })
      }
    }
  } finally {
    done()
  }
}

async function suggestPlan(api: Transport, portfolioId: string, intent: string): Promise<PlanSuggestion> {
  const profile = await call<{ body?: { background?: { database?: string } } }>(
    api,
    'GET',
    `${R}/portfolios/${enc(portfolioId)}/profile`
  ).catch(() => null)
  const text = planMessage(intent, { background: profile?.body?.background?.database || null })
  const { opts, done } = asking()
  try {
    let reply = await ask(SYSTEM_PLAN, text, opts, 'work_order_plan')
    for (let round = 0; ; round++) {
      const got = planFrom(reply)
      if ('none' in got) return got
      try {
        return {
          plan: (await call<{ plan: Record<string, unknown> }>(api, 'POST', `${R}/plan/check`, got)).plan
        }
      } catch (e) {
        if (round >= 1 || !(e instanceof CoreError)) return { plan: got.plan, note: message(e) }
        reply = await ask(SYSTEM_PLAN, text, opts, 'work_order_plan', { answer: reply, refusal: e.message })
      }
    }
  } finally {
    done()
  }
}

/** Put a backup back: the backend plans the restore (its own backup first), the core restores in place, and
 *  the binding follows — or the failure is written down, so the next try finishes it. */
async function restore(api: Transport, backupId: string): Promise<RestoreOutcome> {
  const plan = await backups.planRestore(api, backupId, `rs-${randomUUID().replace(/-/g, '')}`)
  try {
    await restoreModel(api, plan, plan.op_id)
  } catch (e) {
    await backups.restoreFailed(api, backupId, plan.op_id, message(e)).catch(() => undefined)
    return { error: message(e) }
  }
  return { bindingState: (await backups.restored(api, backupId, plan.op_id)).binding_state }
}

export function registerWorkOrderIpc(deps: AiIpcDeps, scheduler: SchedulerDeps): void {
  const api = deps.apiRequest
  const guarded =
    <A extends unknown[], T>(fn: (...args: A) => Promise<T>) =>
    async (_e: unknown, ...args: A): Promise<T | { error: string }> => {
      if (!getSettings().orchestrationEnabled) return { error: OFF }
      try {
        return await fn(...args)
      } catch (e) {
        return { error: message(e) }
      }
    }

  ipcMain.handle(
    'orchestration:work-order:start',
    guarded(async (orderId: string): Promise<RunStart> => {
      const out = await call<{ run_id: string }>(api, 'POST', `${R}/work-orders/${enc(orderId)}/start`, {
        settings: {}
      })
      return started(scheduler, out.run_id)
    })
  )
  ipcMain.handle(
    'orchestration:work-order:follow-up',
    guarded(async (orderId: string): Promise<RunStart> => {
      const out = await call<{ run_id: string }>(api, 'POST', `${R}/work-orders/${enc(orderId)}/follow-up`, {
        settings: {}
      })
      return started(scheduler, out.run_id)
    })
  )
  ipcMain.handle(
    'orchestration:back-to-review',
    guarded(async (portfolioId: string, bindingIds: string[] | null): Promise<RunStart> => {
      const ids = Array.isArray(bindingIds) ? bindingIds.map(String) : null
      const out = await call<{ run_id: string }>(
        api,
        'POST',
        `${R}/portfolios/${enc(String(portfolioId))}/back-to-review`,
        { binding_ids: ids }
      )
      return started(scheduler, out.run_id)
    })
  )
  ipcMain.handle(
    'orchestration:work-order:restore',
    guarded((backupId: string) => restore(api, String(backupId)))
  )
  ipcMain.handle(
    'orchestration:work-order:suggest-filter',
    guarded((portfolioId: string, description: string) =>
      suggestFilter(api, String(portfolioId), String(description ?? '').slice(0, 2000))
    )
  )
  ipcMain.handle(
    'orchestration:work-order:suggest-plan',
    guarded((portfolioId: string, intent: string) =>
      suggestPlan(api, String(portfolioId), String(intent ?? '').slice(0, 4000))
    )
  )
}
