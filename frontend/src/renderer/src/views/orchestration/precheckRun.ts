/**
 * The pre-check as the page sees it, kept outside the page: it runs in the main process and goes on when another
 * work order or page is opened, so its progress and its outcome must still be here on the way back. One at a time,
 * like main's.
 */
import { useSyncExternalStore } from 'react'

import type { PrecheckProgress } from '../../../../shared/orchestration'

export interface PrecheckRun {
  /** The work order it runs for, or ran for last. */
  orderId: string | null
  running: boolean
  progress: PrecheckProgress | null
  /** Why models were left without a verdict, or null after a complete one. */
  outcome: string | null
}

let state: PrecheckRun = { orderId: null, running: false, progress: null, outcome: null }
const listeners = new Set<() => void>()

function set(patch: Partial<PrecheckRun>): void {
  state = { ...state, ...patch }
  for (const l of listeners) l()
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export const usePrecheckRun = (): PrecheckRun => useSyncExternalStore(subscribe, () => state)

/** Pre-check the order's targets that have no verdict yet; resolves when it ends. */
export async function startPrecheck(orderId: string): Promise<void> {
  if (state.running) return
  set({ orderId, running: true, progress: null, outcome: null })
  const off = window.prism.orchestration.onPrecheckProgress((progress) => set({ progress }))
  try {
    const { error } = await window.prism.orchestration.precheck(orderId)
    set({ outcome: error ?? null })
  } catch (e) {
    set({ outcome: e instanceof Error ? e.message : String(e) })
  } finally {
    off()
    set({ running: false })
  }
}

export const stopPrecheck = (): void => void window.prism.orchestration.stopPrecheck()

export const dismissPrecheck = (): void => set({ outcome: null })
