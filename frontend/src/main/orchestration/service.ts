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

import { fetchPricing, getApiKey } from '../ai/client'
import { priceOn } from '../ai/directModels'
import { getModels } from '../ai/models'
import { getActiveProvider } from '../ai/providers/state'
import { providerDefaults } from '../ai/roleDefaults'
import { recordUsage } from '../ai/usage'
import { modelForActive, type AiIpcDeps } from '../ipc/shared'
import { getSettings } from '../settings'
import { PROVIDER_CAPS } from '../../shared/providerCaps'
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
import { adviseMapping } from './mappingPrompt'
import { OFF, track } from './runs'

/** Batches in flight at once. Two, not the import matcher's four: a batch learns the families the
 *  ones before it named, and the fewer run side by side, the fewer near-synonyms a run invents. */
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
  /** Names only; the backend sends each family with its product count. */
  families: string[]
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
  const b = body as { total?: number; items?: ClassifyItem[]; families?: Array<{ name?: unknown }> } | null
  const families = (b?.families ?? [])
    .map((f) => f?.name)
    .filter((name): name is string => typeof name === 'string' && name !== '')
  return { total: b?.total ?? 0, items: b?.items ?? [], families }
}

type Price = { input: number; output: number }

async function priceOf(id: string): Promise<Price | null> {
  const m = getModels().find((x) => x.id === id)
  if (m && PROVIDER_CAPS[m.provider ?? 'openrouter'].pricing === 'list') return priceOn(m) ?? null
  if (!getApiKey('openrouter')) return null
  try {
    return (await fetchPricing([id]))[id] ?? null
  } catch {
    return null
  }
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
      const label = getModels().find((m) => m.id === model)?.label ?? model
      const price = pending.items.length ? await priceOf(model) : null
      const tokens = estimateTokens(pending.items)
      const usd = price
        ? {
            low: (tokens.input.low * price.input + tokens.output.low * price.output) / 1_000_000,
            high: (tokens.input.high * price.input + tokens.output.high * price.output) / 1_000_000
          }
        : null
      return { products: pending.items.length, model, modelLabel: label, usd }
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

    const queue: ClassifyItem[][] = []
    for (let start = 0; start < pending.items.length; start += CLASSIFY_BATCH) {
      queue.push(pending.items.slice(start, start + CLASSIFY_BATCH))
    }
    // Families the run has named so far, shared by the workers: a later batch reuses the spelling an
    // earlier one chose (the backend still matches case-insensitively when it stores them).
    const families = [...pending.families]
    const known = new Set(families.map((f) => f.toLowerCase()))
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

    const worker = async (): Promise<void> => {
      for (;;) {
        const slice = queue.shift()
        if (!slice || controller.signal.aborted) return
        // Switched off mid-run: no further request goes out; what was answered stays.
        if (!getSettings().orchestrationEnabled) {
          halt(OFF)
          return
        }
        let decisions: ClassifyDecision[]
        try {
          const answer = await classifyBatch(slice, families.slice(0, 300), {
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
          if (!answer.complete) return
          decisions = answer.decisions
        } catch (e) {
          if (!controller.signal.aborted && !budget.signal.aborted)
            halt(e instanceof Error ? e.message : String(e))
          return
        }
        let applied: { status: number; body: unknown }
        try {
          applied = await deps.apiRequest('POST', `${base(portfolioId)}/classify/apply`, { decisions })
        } catch (e) {
          halt(e instanceof Error ? e.message : String(e))
          return
        }
        if (applied.status >= 400) {
          halt(`The backend refused a batch of answers (HTTP ${applied.status}${detail(applied.body)}).`)
          return
        }
        for (const d of decisions) {
          if (d.family && !known.has(d.family.toLowerCase())) {
            known.add(d.family.toLowerCase())
            families.push(d.family)
          }
        }
        progress.done += slice.length
        progress.proposed += decisions.filter((d) => d.family).length
        progress.unclassifiable += decisions.filter((d) => !d.family).length
        deps.getWindow()?.webContents.send('orchestration:classify-progress', { ...progress })
        if (budget.signal.aborted) {
          halt(limitReached())
          return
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
