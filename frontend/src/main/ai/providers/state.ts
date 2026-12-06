/**
 * The active provider, as bare module state — deliberately its own file with no imports beyond Node.
 *
 * agent.ts, subagent.ts, critic.ts and reportWriter.ts need to know the active provider to resolve their
 * model DEFAULTS (the ids they also book costs under), but they must not pull in client.ts for it:
 * that would drag `electron` (via secrets) into every test that mocks './client' and nothing
 * else. Same mirroring pattern as the ZDR flag: set from the settings store at startup and on every
 * settings write, never read from the renderer at request time.
 *
 * A run may be bound to a provider of its own (`runWithProvider`): everything it awaits — its rounds,
 * research and review legs, the history summariser — then reads that one, and a switch in Settings
 * while it works changes the next run, not this one.
 */
import { AsyncLocalStorage } from 'node:async_hooks'

import type { ProviderId } from './types'

let _active: ProviderId = 'openrouter'
const bound = new AsyncLocalStorage<ProviderId>()

export function setActiveProvider(p: ProviderId): void {
  _active = p
}

export function getActiveProvider(): ProviderId {
  return bound.getStore() ?? _active
}

/** Run `fn` with `p` as the active provider for everything it awaits. */
export function runWithProvider<T>(p: ProviderId, fn: () => Promise<T>): Promise<T> {
  return bound.run(p, fn)
}
