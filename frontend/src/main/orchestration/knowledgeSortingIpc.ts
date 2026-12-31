/**
 * Sorting the open knowledge entries by family outside a run, on a click: how many questions that is and what it
 * would cost said first, bounded by the cost limit for one run, every request booked with the portfolio
 * (knowledgeSorting.ts).
 */
import { ipcMain } from 'electron'

import { getActiveProvider, runWithProvider } from '../ai/providers/state'
import { recordUsage } from '../ai/usage'
import { pinnedToActiveWorkspace } from '../ai/workspacePin'
import type { AiIpcDeps } from '../ipc/shared'
import { getSettings } from '../settings'
import type { SortingEstimate, SortingOutcome, SortingProgress } from '../../shared/orchestration'
import { classifyModel } from './classifyModel'
import type { Transport } from './coreCalls'
import {
  holdSorting,
  openQuestions,
  sortEntries,
  sortingOutside,
  stopSortingOutside
} from './knowledgeSorting'
import { sortTokens, type SortQuestion } from './knowledgeSortingPrompt'
import { costOf, modelLabel, priceOf } from './pricing'
import { OFF, track } from './runs'
import { batchRunning } from './scheduler'

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

const entriesOf = (questions: SortQuestion[]): number =>
  new Set(questions.flatMap((q) => (q.kind === 'entry' ? [q.entry.id] : q.entries.map((e) => e.id)))).size

async function sort(
  api: Transport,
  portfolioId: string,
  controller: AbortController,
  notify: (p: SortingProgress) => void
): Promise<SortingOutcome> {
  const questions = await openQuestions(api, portfolioId)
  const limit = Number(getSettings().maxCostUsd) || 0
  const budget = new AbortController()
  const unread = new Set<string>()
  let spent = 0
  let done = 0
  let failure: string | undefined
  try {
    await sortEntries(
      questions,
      {
        api,
        portfolioId,
        model: await classifyModel(api, portfolioId),
        signal: controller.signal,
        budget: budget.signal,
        taking: () => getSettings().orchestrationEnabled,
        onCost: (id, s) => {
          spent += Number(s.cost) || 0
          recordUsage(id, s, 'modelling')
          if (limit > 0 && spent >= limit) budget.abort()
        },
        onSpent: () => undefined,
        onBooked: () => undefined,
        onProgress: (n, total) => {
          done = n
          notify({ portfolioId, done: n, total })
        }
      },
      unread
    )
  } catch (e) {
    failure = message(e)
  }
  const total = questions.length
  const rest = `${done} of ${total} questions were answered; what was answered is kept, the other entries stay open for every family.`
  let error: string | undefined
  if (!getSettings().orchestrationEnabled) error = OFF
  else if (failure) error = `${failure} ${rest}`
  else if (controller.signal.aborted) error = `Stopped by you. ${rest}`
  else if (budget.signal.aborted && done < total)
    error = `Stopped at the cost limit of $${limit.toFixed(2)} for one run (Settings → AI → Limits). ${rest}`
  else if (done < total) error = `${rest} Sort again to ask for them.`
  return { portfolioId, done, total, spentUsd: spent, ...(error ? { error } : {}) }
}

export function registerKnowledgeSortingIpc(deps: AiIpcDeps): void {
  const api = deps.apiRequest
  ipcMain.handle('orchestration:sorting:stop', () => stopSortingOutside())

  ipcMain.handle(
    'orchestration:sorting:estimate',
    async (_e, portfolioId: string): Promise<SortingEstimate> => {
      const none = { entries: 0, modelLabel: '', usd: null }
      if (!getSettings().orchestrationEnabled) return { ...none, error: OFF }
      try {
        const questions = await openQuestions(api, portfolioId)
        const model = await classifyModel(api, portfolioId)
        const price = questions.length ? await priceOf(model) : null
        return {
          entries: entriesOf(questions),
          modelLabel: modelLabel(model),
          usd: price ? costOf(sortTokens(questions), price) : null
        }
      } catch (e) {
        return { ...none, error: message(e) }
      }
    }
  )

  ipcMain.handle('orchestration:sorting', async (_e, portfolioId: string): Promise<SortingOutcome> => {
    const none = { portfolioId, done: 0, total: 0, spentUsd: 0 }
    if (!getSettings().orchestrationEnabled) return { ...none, error: OFF }
    if (sortingOutside())
      return { ...none, error: 'Entries are already being sorted: stop that first, or wait.' }
    if (batchRunning())
      return {
        ...none,
        error:
          'A batch run works in this workspace and sorts entries itself. Wait for it to end, then sort what is left.'
      }
    const controller = new AbortController()
    holdSorting(controller)
    const untrack = track(controller)
    try {
      // Bound to where it starts, workspace and provider (precheck.ts).
      const home = await pinnedToActiveWorkspace(api)
      return await runWithProvider(getActiveProvider(), () =>
        sort(home, portfolioId, controller, (p) =>
          deps.getWindow()?.webContents.send('orchestration:sorting-progress', p)
        )
      )
    } catch (e) {
      return { ...none, error: message(e) }
    } finally {
      untrack()
      holdSorting(null)
    }
  })
}
