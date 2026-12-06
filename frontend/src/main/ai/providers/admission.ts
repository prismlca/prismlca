/**
 * Admission per provider: how many requests this app may have in flight with one provider, and one
 * pause shared by all of them once the provider has said it is overloaded.
 *
 * Each request used to back off on its own. One chat barely notices, but several turns at once — a batch
 * run's workers with their research legs, the report writer's lanes — each hit the rate limit, each waited
 * its own backoff and came back together, so the provider saw the same burst again. Here a refusal sets
 * one clock for the provider: every request to it waits until the clock has run out, also the ones that
 * had not failed yet.
 *
 * - **The limit** is high enough that a single chat never waits for it (`DEFAULT_LIMIT`); a caller that
 *   knows how much it runs in parallel lowers it for its provider while it works (`setLimit`).
 * - **The pause** is set by `overloaded`; a refusal that arrives while the pause runs extends it, but is
 *   not a new episode. Listeners hear each new episode (`onOverload`), so a run that starts many requests
 *   can slow down or stop instead of finding out one failed turn at a time.
 *
 * Process memory only: a restart starts with no pause and the default limit.
 */

/** Requests in flight per provider when nobody has set a limit: more than one chat with its research
 *  legs ever starts, so a single conversation never waits here. */
export const DEFAULT_LIMIT = 16

export type OverloadCause = 'busy' | 'offline'

/** A provider started refusing: the first refusal of a pause, not every one inside it. */
export interface OverloadEvent {
  provider: string
  cause: OverloadCause
  /** How long requests to the provider now wait. */
  pauseMs: number
  /** The few words the run bar shows for it (an HTTP status, "connection lost"). */
  detail: string
  at: number
}

interface Gate {
  inFlight: number
  limit: number | null
  /** Whether a pause runs. Ended by its timer, not by reading the clock: the request that set the pause
   *  waits on a timer of the same length (engine.ts), so both end together whatever the clock says. */
  paused: boolean
  pausedUntil: number
  timer?: NodeJS.Timeout
  /** Requests waiting for a slot or for the pause, oldest first. */
  queue: Array<() => void>
  waiting: number
}

const gates = new Map<string, Gate>()
const listeners = new Set<(ev: OverloadEvent) => void>()

const gateOf = (provider: string): Gate => {
  let g = gates.get(provider)
  if (!g) {
    g = { inFlight: 0, limit: null, paused: false, pausedUntil: 0, queue: [], waiting: 0 }
    gates.set(provider, g)
  }
  return g
}

const limitOf = (g: Gate): number => Math.max(1, g.limit ?? DEFAULT_LIMIT)

/** Wake every waiter: each looks again at the pause and for a slot. */
const wake = (g: Gate): void => {
  const queue = g.queue.splice(0)
  for (const fn of queue) fn()
}

/** Resolves on `signal`, or when the gate wakes its waiters (a slot freed, a pause over). */
const sleep = (g: Gate, signal?: AbortSignal): Promise<void> =>
  new Promise((resolve) => {
    if (signal?.aborted) return resolve()
    const done = (): void => {
      signal?.removeEventListener('abort', done)
      const at = g.queue.indexOf(done)
      if (at >= 0) g.queue.splice(at, 1)
      resolve()
    }
    signal?.addEventListener('abort', done, { once: true })
    g.queue.push(done)
  })

/**
 * Wait for the provider's pause to run out and for a free slot, then hold the slot until the returned
 * function is called (calling it twice frees one slot). Aborted while waiting: resolves with a release
 * that frees nothing — the caller looks at its signal and does not send.
 */
export async function admit(provider: string, signal?: AbortSignal): Promise<() => void> {
  const g = gateOf(provider)
  g.waiting++
  try {
    for (;;) {
      if (signal?.aborted) return () => {}
      if (!g.paused && g.inFlight < limitOf(g)) break
      await sleep(g, signal)
    }
  } finally {
    g.waiting--
  }
  g.inFlight++
  let held = true
  return () => {
    if (!held) return
    held = false
    g.inFlight--
    wake(g)
  }
}

/** The provider refused or dropped a request: every request to it waits `pauseMs` from now (or longer,
 *  if a pause already runs longer). Says so to the listeners when no pause was running. */
export function overloaded(provider: string, cause: OverloadCause, pauseMs: number, detail: string): void {
  const g = gateOf(provider)
  const now = Date.now()
  const ms = Math.max(0, pauseMs)
  const fresh = !g.paused
  if (fresh || now + ms > g.pausedUntil) {
    clearTimeout(g.timer)
    g.paused = true
    g.pausedUntil = now + ms
    // Only the latest timer ends the pause: one it replaced must not end the longer pause early.
    const timer: NodeJS.Timeout = setTimeout(() => {
      if (g.timer !== timer) return
      g.paused = false
      g.timer = undefined
      wake(g)
    }, ms)
    timer.unref?.()
    g.timer = timer
  }
  if (!fresh) return
  const ev: OverloadEvent = { provider, cause, pauseMs, detail, at: now }
  for (const fn of listeners) {
    try {
      fn(ev)
    } catch {
      /* a listener's failure is its own */
    }
  }
}

/** Set the provider's limit (null: back to the default). Waiters look again at once. */
export function setLimit(provider: string, limit: number | null): void {
  const g = gateOf(provider)
  g.limit = limit === null ? null : Math.max(1, Math.floor(limit))
  wake(g)
}

/** Hear every new episode of overload, of any provider. Returns the unsubscribe. */
export function onOverload(fn: (ev: OverloadEvent) => void): () => void {
  listeners.add(fn)
  return () => {
    listeners.delete(fn)
  }
}

/** Where the provider stands now, for a board that shows why requests wait. */
export function admissionState(provider: string): {
  inFlight: number
  limit: number
  waiting: number
  pausedForMs: number
} {
  const g = gateOf(provider)
  return {
    inFlight: g.inFlight,
    limit: limitOf(g),
    waiting: g.waiting,
    pausedForMs: g.paused ? Math.max(0, g.pausedUntil - Date.now()) : 0
  }
}

export function _resetAdmissionForTests(): void {
  for (const g of gates.values()) {
    clearTimeout(g.timer)
    wake(g)
  }
  gates.clear()
  listeners.clear()
}
