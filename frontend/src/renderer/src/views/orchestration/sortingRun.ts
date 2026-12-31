/**
 * Sorting knowledge entries by family as the page sees it, kept outside the page: it runs in the main process and goes
 * on when another tab is opened, so its progress and its outcome must still be here on the way back.
 */
import { useSyncExternalStore } from 'react'

import type { SortingProgress } from '../../../../shared/orchestration'

export interface SortingRun {
  portfolioId: string | null
  running: boolean
  progress: SortingProgress | null
  /** Why entries were left unsorted, or null after a complete one. */
  outcome: string | null
}

let state: SortingRun = { portfolioId: null, running: false, progress: null, outcome: null }
const listeners = new Set<() => void>()

function set(patch: Partial<SortingRun>): void {
  state = { ...state, ...patch }
  for (const l of listeners) l()
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export const useSortingRun = (): SortingRun => useSyncExternalStore(subscribe, () => state)

/** Sort the portfolio's open entries; resolves when it ends. */
export async function startSorting(portfolioId: string): Promise<void> {
  if (state.running) return
  set({ portfolioId, running: true, progress: null, outcome: null })
  const off = window.prism.orchestration.onSortingProgress((progress) => set({ progress }))
  try {
    const { error } = await window.prism.orchestration.sortKnowledge(portfolioId)
    set({ outcome: error ?? null })
  } catch (e) {
    set({ outcome: e instanceof Error ? e.message : String(e) })
  } finally {
    off()
    set({ running: false })
  }
}

export const stopSorting = (): void => void window.prism.orchestration.stopSorting()

export const dismissSorting = (): void => set({ outcome: null })
