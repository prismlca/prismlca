/**
 * The orchestration mode's model calls, main-side because that is where the models live: the
 * classification run over a portfolio's pending products, its cost estimate, and the column mapping
 * proposed on request. The backend holds the data and decides what an answer may change; this module
 * only asks and hands the answers over, like the import matcher (ipc/import.ts).
 *
 * Nothing here runs while the mode is switched off (Settings → General → Experimental): a call that
 * arrives anyway is answered with an error, never with a request to a provider, and switching it off
 * aborts the requests in flight (runs.ts).
 */
import { ipcMain } from 'electron'

import { getActiveProvider } from '../ai/providers/state'
import { providerDefaults } from '../ai/roleDefaults'
import { recordUsage } from '../ai/usage'
import { modelForActive, type AiIpcDeps } from '../ipc/shared'
import { getSettings } from '../settings'
import type {
  ClassifyEstimate,
  ClassifyProgress,
  ClassifyResult,
  MappingAdvice,
  MappingColumnSample
} from '../../shared/orchestration'
import {
  CLASSIFY_BATCH,
  classifyBatch,
  estimateTokens,
  type ClassifyDecision,
  type ClassifyItem
} from './classifyPrompt'
import { BatchQueue, FamilyMemory, type KnownFamily } from './classifyBatches'
import { adviseMapping } from './mappingPrompt'
import { costOf, modelLabel, priceOf } from './pricing'
import { OFF, track } from './runs'

/** Batches in flight at once. Two, not the import matcher's four: a batch learns the families the
 *  ones before it named, and two are easily kept to unrelated products (classifyBatches.ts). */
const CONCURRENCY = 2

let activeRun: AbortController | null = null

/** Whether a classification run is in flight (main/keepAwake.ts). */
export function classifyRunning(): boolean {
  return activeRun !== null
}

const base = (portfolioId: string): string =>
  `/api/v1/orchestration/portfolios/${encodeURIComponent(portfolioId)}`

const detail = (body: unknown): string => {
  const msg = (body as { error?: { message?: string } } | null)?.error?.message
  return msg ? `: ${msg}` : ''
}

interface Pending {
  total: number
  items: ClassifyItem[]
  families: KnownFamily[]
}

/** The model a portfolio classifies with: its profile's choice, else the import matcher's, else the
 *  provider's default for matching. A choice made under another provider reads as not set. */
async function classifyModel(deps: AiIpcDeps, portfolioId: string): Promise<string> {
  const { status, body } = await deps.apiRequest('GET', `${base(portfolioId)}/profile`)
  const chosen =
    status < 400 ? (body as { body?: { roles?: { classify?: string } } } | null)?.body?.roles?.classify : ''
  return (
    modelForActive(chosen || undefined) ||
    modelForActive(getSettings().matchModel) ||
    providerDefaults(getActiveProvider()).match
  )
}

async function loadPending(deps: AiIpcDeps, portfolioId: string): Promise<Pending | string> {
  const { status, body } = await deps.apiRequest('GET', `${base(portfolioId)}/classify/pending`)
  if (status >= 400)
    return `Could not load the products waiting for a family (HTTP ${status}${detail(body)}).`
  const b = body as { total?: number; items?: ClassifyItem[]; families?: Partial<KnownFamily>[] } | null
  const families = (b?.families ?? []).flatMap((f) =>
    typeof f?.name === 'string' && f.name
      ? [{ name: f.name, products: Number(f.products) || 0, categories: f.categories ?? [] }]
      : []
  )
  return { total: b?.total ?? 0, items: b?.items ?? [], families }
}

export function registerOrchestrationIpc(deps: AiIpcDeps): void {
  ipcMain.handle('orchestration:classify:stop', () => {
    activeRun?.abort()
  })

  /** What a run over the pending products would cost — shown before anyone starts one. */
  ipcMain.handle(
    'orchestration:classify:estimate',
    async (_e, portfolioId: string): Promise<ClassifyEstimate> => {
      const empty = { products: 0, model: '', modelLabel: '', usd: null }
      if (!getSettings().orchestrationEnabled) return { ...empty, error: OFF }
      const pending = await loadPending(deps, portfolioId)
      if (typeof pending === 'string') return { ...empty, error: pending }
      const model = await classifyModel(deps, portfolioId)
      const price = pending.items.length ? await priceOf(model) : null
      const usd = price ? costOf(estimateTokens(pending.items, pending.families), price) : null
      return { products: pending.items.length, model, modelLabel: modelLabel(model), usd }
    }
  )

  /**
   * Propose a family for every pending product. Answers go to the backend batch by batch, so a run
   * that stops half way keeps what it was paid for; the rest stay pending for the next run.
   */
  ipcMain.handle('orchestration:classify', async (_e, portfolioId: string): Promise<ClassifyResult> => {
    const settings = getSettings()
    const progress: ClassifyProgress = { done: 0, total: 0, proposed: 0, unclassifiable: 0 }
    if (!settings.orchestrationEnabled) return { ...progress, error: OFF }
    if (activeRun && !activeRun.signal.aborted) {
      return { ...progress, error: 'A classification run is still in progress — stop it first, or wait.' }
    }
    const pending = await loadPending(deps, portfolioId)
    if (typeof pending === 'string') return { ...progress, error: pending }
    progress.total = pending.items.length
    if (!pending.items.length) return progress
    const model = await classifyModel(deps, portfolioId)

    const queue = new BatchQueue(pending.items, CLASSIFY_BATCH)
    const families = new FamilyMemory(pending.families)
    const limit = Number(settings.maxCostUsd) || 0
    let spent = 0

    const controller = new AbortController()
    activeRun = controller
    const untrack = track(controller)
    // Tripped by the spend itself, so a request that would start past the limit (a retry included)
    // never goes out.
    const budget = new AbortController()
    let failure: string | undefined
    const halt = (reason?: string): void => {
      if (reason && !failure) failure = reason
      controller.abort()
    }
    const limitReached = (): string =>
      `Stopped at the cost limit of $${limit.toFixed(2)} for one run (Settings → AI → Limits). ` +
      `${progress.done} of ${progress.total} products were asked; the rest stay pending.`

    /** One batch asked, handed over and learned from. False: the worker that asked it stops. */
    const ask = async (planned: ClassifyItem[]): Promise<boolean> => {
      // Read again before it goes out: an import since the start may have changed a product or made one of its
      // columns private, and a person may have given it a family.
      const now = await loadPending(deps, portfolioId)
      if (typeof now === 'string') {
        halt(now)
        return false
      }
      // Switched off mid-run: no further request goes out; what was answered stays.
      if (!getSettings().orchestrationEnabled) {
        halt(OFF)
        return false
      }
      const waiting = new Map(now.items.map((it) => [it.product_id, it]))
      const items = planned.flatMap((it) => waiting.get(it.product_id) ?? [])
      if (controller.signal.aborted || budget.signal.aborted) return false
      if (!items.length) {
        progress.done += planned.length
        return true
      }
      let decisions: ClassifyDecision[]
      try {
        const answer = await classifyBatch(items, families.shownTo(items), {
          model,
          signal: controller.signal,
          maxTokens: settings.maxTokens,
          budget: budget.signal,
          onCost: (id, sample) => {
            spent += Number(sample.cost) || 0
            recordUsage(id, sample, 'import')
            if (limit > 0 && spent >= limit) budget.abort()
          }
        })
        // A batch cut off mid-answer is dropped whole: its products stay pending.
        if (!answer.complete) return false
        decisions = answer.decisions
      } catch (e) {
        if (!controller.signal.aborted && !budget.signal.aborted)
          halt(e instanceof Error ? e.message : String(e))
        return false
      }
      let applied: { status: number; body: unknown }
      try {
        applied = await deps.apiRequest('POST', `${base(portfolioId)}/classify/apply`, { decisions })
      } catch (e) {
        halt(e instanceof Error ? e.message : String(e))
        return false
      }
      if (applied.status >= 400) {
        halt(`The backend refused a batch of answers (HTTP ${applied.status}${detail(applied.body)}).`)
        return false
      }
      const category = new Map(items.map((it) => [it.product_id, it.category]))
      for (const d of decisions) if (d.family) families.learn(d.family, category.get(d.product_id) ?? null)
      progress.done += planned.length
      progress.proposed += decisions.filter((d) => d.family).length
      progress.unclassifiable += decisions.filter((d) => !d.family).length
      deps.getWindow()?.webContents.send('orchestration:classify-progress', { ...progress })
      if (budget.signal.aborted) {
        halt(limitReached())
        return false
      }
      return true
    }

    const worker = async (): Promise<void> => {
      for (;;) {
        const batch = await queue.next()
        if (!batch) return
        try {
          if (controller.signal.aborted || !(await ask(batch.items))) return
        } finally {
          queue.done(batch)
        }
      }
    }

    try {
      await Promise.all(Array.from({ length: Math.min(CONCURRENCY, queue.length) }, worker))
    } finally {
      untrack()
      if (activeRun === controller) activeRun = null
    }
    // Switched off mid-run: the requests in flight were aborted with OFF as the reason.
    if (!failure && controller.signal.reason === OFF) failure = OFF
    if (!failure && budget.signal.aborted && progress.done < progress.total) failure = limitReached()
    if (failure) return { ...progress, error: failure }
    if (controller.signal.aborted && progress.done < progress.total) {
      return {
        ...progress,
        error: `Stopped by you. ${progress.done} of ${progress.total} products were asked; the rest stay pending.`
      }
    }
    return progress
  })

  /** A mapping proposal from a model, for the columns of one upload — only when asked for. */
  ipcMain.handle(
    'orchestration:suggest-mapping',
    async (_e, portfolioId: string, columns: MappingColumnSample[]): Promise<MappingAdvice> => {
      if (!getSettings().orchestrationEnabled) return { columns: {}, key: [], error: OFF }
      const clean = (Array.isArray(columns) ? columns : []).slice(0, 200).map((c) => ({
        key: String(c?.key ?? ''),
        examples: (Array.isArray(c?.examples) ? c.examples : [])
          .slice(0, 5)
          .map((x) => String(x).slice(0, 80))
      }))
      if (!clean.length) return { columns: {}, key: [], error: 'The list has no columns.' }
      const controller = new AbortController()
      const untrack = track(controller)
      try {
        const model = await classifyModel(deps, portfolioId)
        // Switched off while the model was looked up: nothing goes out.
        if (controller.signal.aborted || !getSettings().orchestrationEnabled) {
          return { columns: {}, key: [], error: OFF }
        }
        return await adviseMapping(clean, {
          model,
          signal: controller.signal,
          onCost: (id, sample) => recordUsage(id, sample, 'import')
        })
      } catch (e) {
        if (controller.signal.reason === OFF) return { columns: {}, key: [], error: OFF }
        return { columns: {}, key: [], error: e instanceof Error ? e.message : String(e) }
      } finally {
        untrack()
      }
    }
  )
}
