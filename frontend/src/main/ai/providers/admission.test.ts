import { afterEach, describe, expect, it, vi } from 'vitest'

import {
  DEFAULT_LIMIT,
  _resetAdmissionForTests,
  admissionState,
  admit,
  onOverload,
  overloaded,
  setLimit
} from './admission'

/**
 * Admission per provider: a limit on requests in flight that a single chat never meets, a pause that a
 * refusal sets for every request to the provider at once, and one event per episode of overload.
 */
afterEach(() => {
  vi.useRealTimers()
  _resetAdmissionForTests()
})

const settledSoon = async (p: Promise<unknown>): Promise<boolean> => {
  let done = false
  void p.then(() => (done = true))
  await new Promise((resolve) => setImmediate(resolve))
  return done
}

describe('admission per provider', () => {
  it('lets a chat’s requests through at once, and holds the ones above a limit until a slot frees', async () => {
    const held = await Promise.all(Array.from({ length: DEFAULT_LIMIT }, () => admit('anthropic')))
    expect(admissionState('anthropic').inFlight).toBe(DEFAULT_LIMIT)
    setLimit('anthropic', 2)
    const next = admit('anthropic')
    expect(await settledSoon(next)).toBe(false)
    for (const release of held.slice(0, DEFAULT_LIMIT - 1)) release()
    expect(await settledSoon(next)).toBe(true)
    // Another provider was never held.
    expect(await settledSoon(admit('openai'))).toBe(true)
  })

  it('makes every request to the provider wait out a refusal, including those that had not failed', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] })
    overloaded('anthropic', 'busy', 2000, 'HTTP 529')
    const waiting = admit('anthropic')
    expect(await settledSoon(waiting)).toBe(false)
    expect(admissionState('anthropic').waiting).toBe(1)
    await vi.advanceTimersByTimeAsync(1999)
    expect(await settledSoon(waiting)).toBe(false)
    await vi.advanceTimersByTimeAsync(1)
    expect(await settledSoon(waiting)).toBe(true)
  })

  it('tells listeners once per episode: a refusal inside a running pause extends it quietly', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] })
    const heard = vi.fn()
    onOverload(heard)
    overloaded('anthropic', 'busy', 1000, 'HTTP 529')
    overloaded('anthropic', 'busy', 3000, 'HTTP 529')
    expect(heard).toHaveBeenCalledTimes(1)
    expect(heard.mock.calls[0][0]).toMatchObject({ provider: 'anthropic', cause: 'busy', detail: 'HTTP 529' })
    const waiting = admit('anthropic')
    await vi.advanceTimersByTimeAsync(1500)
    expect(await settledSoon(waiting)).toBe(false)
    await vi.advanceTimersByTimeAsync(1500)
    expect(await settledSoon(waiting)).toBe(true)
    overloaded('anthropic', 'offline', 500, 'connection lost')
    expect(heard).toHaveBeenCalledTimes(2)
  })

  it('a request stopped while it waits sends nothing and holds no slot', async () => {
    setLimit('anthropic', 1)
    const first = await admit('anthropic')
    const stop = new AbortController()
    const second = admit('anthropic', stop.signal)
    stop.abort()
    const release = await second
    release()
    expect(admissionState('anthropic').inFlight).toBe(1)
    first()
    first()
    expect(admissionState('anthropic').inFlight).toBe(0)
  })
})
