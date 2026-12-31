/**
 * Fetching product photos as the page sees it, kept outside the page like the classification run (classifyRun.ts): it
 * runs in the main process and goes on when you open another page. One at a time, like main's.
 */
import { useSyncExternalStore } from 'react'

import type { PhotoFetchProgress } from '../../../../shared/orchestration'

interface PhotoRunState {
  portfolioId: string | null
  running: boolean
  progress: PhotoFetchProgress | null
  /** What the last fetch ended with. */
  outcome: string | null
  /** Bumped when one ends, so the page reads the photos again. */
  finished: number
}

let state: PhotoRunState = { portfolioId: null, running: false, progress: null, outcome: null, finished: 0 }
const listeners = new Set<() => void>()

function set(patch: Partial<PhotoRunState>): void {
  state = { ...state, ...patch }
  for (const l of listeners) l()
}

function subscribe(fn: () => void): () => void {
  listeners.add(fn)
  return () => listeners.delete(fn)
}

export const usePhotoRun = (): PhotoRunState => useSyncExternalStore(subscribe, () => state)

const summary = (p: PhotoFetchProgress): string =>
  `${p.saved.toLocaleString('en')} ${p.saved === 1 ? 'photo' : 'photos'} saved${
    p.failed ? `, ${p.failed.toLocaleString('en')} could not be fetched` : ''
  }.`

export async function startPhotos(portfolioId: string, hosts: string[]): Promise<void> {
  if (state.running) return
  set({ portfolioId, running: true, progress: null, outcome: null })
  const off = window.prism.orchestration.onPhotoProgress((p) => set({ progress: p }))
  try {
    const r = await window.prism.orchestration.fetchPhotos(portfolioId, hosts)
    set({ outcome: [r.error, r.done || !r.error ? summary(r) : null].filter(Boolean).join(' ') })
  } catch (e) {
    set({ outcome: e instanceof Error ? e.message : String(e) })
  } finally {
    off()
    set({ running: false, finished: state.finished + 1 })
  }
}

export const stopPhotos = (): void => void window.prism.orchestration.stopPhotos()

export const dismissPhotos = (): void => set({ outcome: null })
