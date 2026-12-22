/**
 * The pre-check of a knowledge re-check: on a click, a model reads each target's dossier and says which open entries
 * would change the model — what it would cost said first, bounded by the cost limit for one run, every request booked
 * with the work order. Advice for the person who starts the re-check: no target is left out, and the AI worker is
 * not told what it said (knowledge_precheck.py).
 *
 * The verdicts are kept target by target, so a pre-check that stops half way keeps what it was paid for, and the
 * next one asks only what is left.
 */
import { ipcMain } from 'electron'

import { getActiveProvider, runWithProvider } from '../ai/providers/state'
import { providerDefaults } from '../ai/roleDefaults'
import type { CostSample } from '../ai/stream'
import { recordUsage } from '../ai/usage'
import { pinnedToActiveWorkspace } from '../ai/workspacePin'
import { modelForActive, type AiIpcDeps } from '../ipc/shared'
import { getSettings } from '../settings'
import type { PrecheckEstimate, PrecheckOutcome, PrecheckProgress } from '../../shared/orchestration'
import { CoreError, call, type Transport } from './coreCalls'
import { precheckOne, precheckTokens, type Dossier } from './precheckPrompt'
import { costOf, modelLabel, priceOf } from './pricing'
import type { Profile } from './runRecords'
import { OFF, track } from './runs'

/** Requests in flight at once. They are independent; more would let the spend run further past its limit. */
const CONCURRENCY = 3
/** Dossiers read for the estimate, spread over the targets; the rest are taken to be like them. */
const SAMPLE = 6

const R = '/api/v1/orchestration'
const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))
const url = (orderId: string, rest = ''): string =>
  `${R}/work-orders/${encodeURIComponent(orderId)}/precheck${rest ? `/${encodeURIComponent(rest)}` : ''}`

let active: AbortController | null = null

/** Whether a pre-check is in flight (ai/activeWork.ts). */
export function precheckRunning(): boolean {
  return active !== null
}

const waitingFor = (api: Transport, orderId: string): Promise<{ portfolio_id: string; products: string[] }> =>
  call(api, 'GET', url(orderId))

/** The model that pre-checks: the profile's review model, else Settings', else the provider's default for reviews —
 *  it argues against a finished model, which is what a review does. */
async function reviewer(api: Transport, portfolioId: string): Promise<string> {
  const profile = await call<{ body?: Profile }>(
    api,
    'GET',
    `${R}/portfolios/${encodeURIComponent(portfolioId)}/profile`
  )
  return (
    modelForActive(profile.body?.roles?.review || undefined) ||
    modelForActive(getSettings().reviewModel) ||
    providerDefaults(getActiveProvider()).review
  )
}

/** A target whose model or entries moved since the dry run: it is left without a verdict, the others go on. */
const moved = (e: unknown): boolean => e instanceof CoreError && e.code === 'dry_run_outdated'

async function estimate(api: Transport, orderId: string): Promise<PrecheckEstimate> {
  const { portfolio_id, products } = await waitingFor(api, orderId)
  const model = await reviewer(api, portfolio_id)
  const out = { targets: products.length, modelLabel: modelLabel(model), usd: null }
  const price = products.length ? await priceOf(model) : null
  if (!price) return out
  const step = Math.max(1, products.length / SAMPLE)
  const sample: Dossier[] = []
  for (let i = 0; i < products.length && sample.length < SAMPLE; i += step) {
    try {
      sample.push(await call<Dossier>(api, 'GET', url(orderId, products[Math.floor(i)])))
    } catch (e) {
      if (!moved(e)) throw e
    }
  }
  if (!sample.length) return out
  const usd = costOf(precheckTokens(sample), price)
  const scale = products.length / sample.length
  return { ...out, usd: { low: usd.low * scale, high: usd.high * scale } }
}

async function precheck(
  api: Transport,
  orderId: string,
  controller: AbortController,
  notify: (p: PrecheckProgress) => void
): Promise<PrecheckOutcome> {
  const settings = getSettings()
  const { portfolio_id, products } = await waitingFor(api, orderId)
  const model = await reviewer(api, portfolio_id)
  const progress: PrecheckProgress = { orderId, done: 0, total: products.length }
  const limit = Number(settings.maxCostUsd) || 0
  // Tripped by the spend itself, so a request that would start past the limit (a retry included) never goes out.
  const budget = new AbortController()
  const booked: Promise<unknown>[] = []
  let spent = 0
  let unread = 0
  let changed = 0
  let failure: string | undefined
  const halt = (reason: string): void => {
    failure ??= reason
    controller.abort()
  }
  const onCost = (id: string, s: CostSample): void => {
    spent += Number(s.cost) || 0
    recordUsage(id, s, 'modelling')
    booked.push(
      call(api, 'POST', url(orderId, 'book'), {
        request_id: s.requestId,
        model: id,
        cost_usd: s.cost,
        prompt: s.prompt,
        cached: s.cached,
        completion: s.completion
      }).catch((e: unknown) => halt(`A request could not be booked: ${message(e)}`))
    )
    if (limit > 0 && spent >= limit) budget.abort()
  }

  const one = async (productId: string): Promise<void> => {
    const d = await call<Dossier>(api, 'GET', url(orderId, productId))
    if (controller.signal.aborted || budget.signal.aborted) return
    const opts = {
      model,
      signal: controller.signal,
      budget: budget.signal,
      maxTokens: settings.maxTokens,
      onCost
    }
    const answers = await precheckOne(d, opts)
    if (answers) {
      await call(api, 'POST', url(orderId, productId), {
        fingerprint: d.fingerprint,
        revision: d.revision,
        family: d.family,
        model,
        cut: d.cut,
        answers
      })
      progress.done += 1
      notify({ ...progress })
    } else if (!controller.signal.aborted && !budget.signal.aborted) unread += 1
  }

  const queue = [...products]
  const worker = async (): Promise<void> => {
    for (let id = queue.shift(); id; id = queue.shift()) {
      if (controller.signal.aborted || budget.signal.aborted) return
      if (!getSettings().orchestrationEnabled) return halt(OFF)
      try {
        await one(id)
      } catch (e) {
        if (moved(e)) changed += 1
        else if (!controller.signal.aborted && !budget.signal.aborted) halt(message(e))
      }
    }
  }
  notify({ ...progress })
  await Promise.all(Array.from({ length: CONCURRENCY }, worker))
  await Promise.all(booked)

  const left = progress.total - progress.done
  const rest = `${progress.done} of ${progress.total} models were pre-checked; what was answered is kept.`
  let error: string | undefined
  if (controller.signal.reason === OFF) error = OFF
  else if (failure) error = `${failure} ${rest}`
  else if (controller.signal.aborted) error = `Stopped by you. ${rest}`
  else if (budget.signal.aborted && left)
    error = `Stopped at the cost limit of $${limit.toFixed(2)} for one run (Settings → AI → Limits). ${rest}`
  else if (left)
    error = [
      rest,
      changed ? `${changed} changed since the dry run: dry run again to include them.` : '',
      unread ? `${unread} got no usable answer: pre-check again to ask for them.` : ''
    ]
      .filter(Boolean)
      .join(' ')
  return { ...progress, spentUsd: spent, ...(error ? { error } : {}) }
}

export function registerPrecheckIpc(deps: AiIpcDeps): void {
  const api = deps.apiRequest
  ipcMain.handle('orchestration:precheck:stop', () => active?.abort())

  ipcMain.handle(
    'orchestration:precheck:estimate',
    async (_e, orderId: string): Promise<PrecheckEstimate> => {
      const none = { targets: 0, modelLabel: '', usd: null }
      if (!getSettings().orchestrationEnabled) return { ...none, error: OFF }
      try {
        return await estimate(api, orderId)
      } catch (e) {
        return { ...none, error: message(e) }
      }
    }
  )

  ipcMain.handle('orchestration:precheck', async (_e, orderId: string): Promise<PrecheckOutcome> => {
    const none = { orderId, done: 0, total: 0, spentUsd: 0 }
    if (!getSettings().orchestrationEnabled) return { ...none, error: OFF }
    if (active) return { ...none, error: 'A pre-check is still in progress: stop it first, or wait.' }
    const controller = new AbortController()
    active = controller
    const untrack = track(controller)
    try {
      // Bound to where it starts: after a workspace switch the backend refuses its requests, and a provider chosen
      // meanwhile would answer in the name of the model picked here.
      const home = await pinnedToActiveWorkspace(api)
      return await runWithProvider(getActiveProvider(), () =>
        precheck(home, orderId, controller, (p) =>
          deps.getWindow()?.webContents.send('orchestration:precheck-progress', p)
        )
      )
    } catch (e) {
      return { ...none, error: message(e) }
    } finally {
      untrack()
      active = null
    }
  })
}
