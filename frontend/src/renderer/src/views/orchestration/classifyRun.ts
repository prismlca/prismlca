/**
 * The classification run as the page sees it, kept outside the page: the run lives in the main process
 * and goes on when you open another page, so its progress and its outcome must still be here when you
 * come back. One run at a time, like main's.
 */
import { useSyncExternalStore } from 'react'

import type { ClassifyProgress } from '../../../../shared/orchestration'

export interface RunState {
  portfolioId: string | null
  running: boolean
  progress: ClassifyProgress | null
  /** What the last run ended with: an error or stop, or null after a clean finish. */
  outcome: string | null
  /** Bumped when a run ends, so the page reloads the products. */
  finished: number
}

let state: RunState = { portfolioId: null, running: false, progress: null, outcome: null, finished: 0 }
const listeners = new Set<() => void>()

function set(patch: Partial<RunState>): void {
  state = { ...state, ...patch }
  for (const l of listeners) l()
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export function useClassifyRun(): RunState {
  return useSyncExternalStore(subscribe, () => state)
}

/** Start a run over the portfolio's pending products; resolves when it ends. */
export async function startClassify(portfolioId: string): Promise<void> {
  if (state.running) return
  set({ portfolioId, running: true, progress: null, outcome: null })
  const off = window.prism.orchestration.onClassifyProgress((p) => set({ progress: p }))
  try {
    const result = await window.prism.orchestration.classify(portfolioId)
    set({ progress: result, outcome: result.error ?? null })
  } catch (e) {
    set({ outcome: e instanceof Error ? e.message : String(e) })
  } finally {
    off()
    set({ running: false, finished: state.finished + 1 })
  }
}

export function stopClassify(): void {
  void window.prism.orchestration.stopClassify()
}

export function dismissOutcome(): void {
  set({ outcome: null })
}
