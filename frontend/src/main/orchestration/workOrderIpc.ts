/**
 * The window's handle on work orders where the main process is needed: what starting one would hand to an AI
 * worker and hold back of the budget, said before the start; starting it (its run is a batch run like any other,
 * worked by scheduler.ts), starting the follow-up run of the targets a person answered, putting a backup back
 * through the core, and asking a model to propose a filter or a plan — with what that may cost, said on the
 * buttons. The run that gives outdated models back to review without a run (recomputeWork.ts) starts here too.
 * Everything else of a work order — the draft, the preview, the dry run, the answers — the window reads and
 * writes through the mode's own routes.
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
import type {
  FilterSuggestion,
  PlanSuggestion,
  ProposalEstimate,
  RestoreOutcome,
  RunStart,
  StartShown,
  WorkOrderPreview
} from '../../shared/orchestration'
import { CoreError, call, restoreModel, type Transport } from './coreCalls'
import { previewOf } from './costs'
import { backups } from './maintenanceRecords'
import { costOf, modelLabel, priceOf } from './pricing'
import { runs, type Profile } from './runRecords'
import { OFF, track } from './runs'
import { startRun, type SchedulerDeps } from './scheduler'
import { workerModel } from './taskWork'
import {
  MAX_DESCRIPTION,
  MAX_INTENT,
  SYSTEM_FILTER,
  SYSTEM_PLAN,
  ask,
  filterFrom,
  filterMessage,
  planFrom,
  planMessage,
  proposalTokens,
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

const count = (n: unknown): number | undefined =>
  typeof n === 'number' && Number.isInteger(n) && n >= 0 ? n : undefined

/** What the person was shown before the start: how many targets go to an AI worker and how many the run takes in
 *  all (they share its requests). The backend refuses a start that would now send or take more. */
function shown(seen: unknown): { ai_targets?: number; queued_targets?: number } {
  const s = (seen ?? {}) as Partial<StartShown>
  const ai = count(s.ai)
  return ai === undefined ? {} : { ai_targets: ai, queued_targets: count(s.queued) }
}

/** Start the run a work order's backend call created; a run that cannot start waits with the reason. */
async function started(scheduler: SchedulerDeps, runId: string): Promise<RunStart> {
  const refused = await startRun(scheduler, runId)
  if (!refused) return { runId }
  await runs.setState(scheduler.apiRequest, runId, 'interrupted', refused).catch(() => undefined)
  return { runId, error: refused }
}

/** What starting the order — or, `follow`, running its answered targets — would hand out and hold back, under the
 *  portfolio's profile as it is now: the run freezes that profile when it is created. A target an AI worker
 *  changes is briefed and capped like a pilot (taskWork.ts). */
async function previewStart(api: Transport, orderId: string, follow: boolean): Promise<WorkOrderPreview> {
  const counts = await call<{ portfolio_id: string; agent: number; plan: number; none: number }>(
    api,
    'GET',
    `${R}/work-orders/${enc(orderId)}/start-preview${follow ? '?follow=true' : ''}`
  )
  const portfolioId = counts.portfolio_id
  const profile = await call<{ body?: Profile & { concurrency?: number } }>(
    api,
    'GET',
    `${R}/portfolios/${enc(portfolioId)}/profile`
  )
  const booked = await runs.list(api, portfolioId)
  const body = profile.body ?? {}
  return {
    // The plan's targets cost nothing but are the run's products all the same: its workers and its request
    // limit, and so its worst overrun, count them too.
    ...previewOf(
      body,
      counts.agent,
      booked.dearest_request_usd ?? 0,
      booked.ledger_requests ?? 0,
      counts.agent + counts.plan
    ),
    planned: counts.plan,
    ending: counts.none,
    modelLabel: modelLabel(workerModel(body, getActiveProvider(), 'pilot'))
  }
}

const familiesOf = async (api: Transport, portfolioId: string): Promise<string[]> =>
  (
    await call<{ families?: Array<{ name?: string }> }>(
      api,
      'GET',
      `${R}/portfolios/${enc(portfolioId)}/families`
    ).catch(() => ({ families: [] }))
  ).families
    ?.map((f) => f.name ?? '')
    .filter(Boolean) ?? []

const backgroundOf = async (api: Transport, portfolioId: string): Promise<string | null> =>
  (
    await call<{ body?: { background?: { database?: string } } }>(
      api,
      'GET',
      `${R}/portfolios/${enc(portfolioId)}/profile`
    ).catch(() => null)
  )?.body?.background?.database || null

/** Tokens of a typical answer: a filter is one line, a plan a few steps of JSON. */
const TYPICAL_FILTER = 80
const TYPICAL_PLAN = 600

/** What "Propose a filter" and "Propose a plan" may cost with the model that answers them, said on their buttons. */
async function estimateProposals(api: Transport, portfolioId: string): Promise<ProposalEstimate> {
  const model = proposer()
  const { fields } = await call<{ fields: FilterField[] }>(api, 'GET', `${R}/filter`)
  const families = await familiesOf(api, portfolioId)
  const context = { background: await backgroundOf(api, portfolioId) }
  const price = await priceOf(model)
  const filter = proposalTokens(
    SYSTEM_FILTER,
    {
      shortest: filterMessage('', fields, families),
      longest: filterMessage('x'.repeat(MAX_DESCRIPTION), fields, families)
    },
    TYPICAL_FILTER
  )
  const plan = proposalTokens(
    SYSTEM_PLAN,
    { shortest: planMessage('', context), longest: planMessage('x'.repeat(MAX_INTENT), context) },
    TYPICAL_PLAN
  )
  return {
    model,
    modelLabel: modelLabel(model),
    filterUsd: price ? costOf(filter, price) : null,
    planUsd: price ? costOf(plan, price) : null
  }
}

async function suggestFilter(
  api: Transport,
  portfolioId: string,
  description: string
): Promise<FilterSuggestion> {
  const { fields } = await call<{ fields: FilterField[] }>(api, 'GET', `${R}/filter`)
  const families = await familiesOf(api, portfolioId)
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
  const text = planMessage(intent, { background: await backgroundOf(api, portfolioId) })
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
    'orchestration:work-order:preview',
    guarded((orderId: string, follow: boolean) => previewStart(api, String(orderId), follow === true))
  )
  ipcMain.handle(
    'orchestration:work-order:proposal-estimate',
    guarded((portfolioId: string) => estimateProposals(api, String(portfolioId)))
  )
  ipcMain.handle(
    'orchestration:work-order:start',
    guarded(async (orderId: string, seen?: StartShown): Promise<RunStart> => {
      const out = await call<{ run_id: string }>(api, 'POST', `${R}/work-orders/${enc(orderId)}/start`, {
        settings: {},
        ...shown(seen)
      })
      return started(scheduler, out.run_id)
    })
  )
  ipcMain.handle(
    'orchestration:work-order:follow-up',
    guarded(async (orderId: string, seen?: StartShown): Promise<RunStart> => {
      const out = await call<{ run_id: string }>(api, 'POST', `${R}/work-orders/${enc(orderId)}/follow-up`, {
        settings: {},
        ...shown(seen)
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
      suggestFilter(api, String(portfolioId), String(description ?? '').slice(0, MAX_DESCRIPTION))
    )
  )
  ipcMain.handle(
    'orchestration:work-order:suggest-plan',
    guarded((portfolioId: string, intent: string) =>
      suggestPlan(api, String(portfolioId), String(intent ?? '').slice(0, MAX_INTENT))
    )
  )
}
