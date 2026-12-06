import { describe, expect, it } from 'vitest'

import { RunHost } from './runHost'

const later = (): { promise: Promise<void>; resolve: () => void } => {
  let resolve = (): void => {}
  const promise = new Promise<void>((r) => (resolve = r))
  return { promise, resolve }
}

describe('RunHost', () => {
  it('runs a chat’s turns one after another and lets a newer one supersede the older', async () => {
    const host = new RunHost(new Map())
    const order: string[] = []
    const gate = later()
    const first = host.start(
      'c',
      async (controller) => {
        order.push('first starts')
        await gate.promise
        order.push(`first ends ${controller.signal.aborted ? 'aborted' : 'clean'}`)
        return 'first'
      },
      () => 'first queued'
    )
    await new Promise((r) => setTimeout(r, 0)) // the first has started
    const second = host.start(
      'c',
      async () => {
        order.push('second starts')
        return 'second'
      },
      () => 'second queued'
    )
    expect(host.isRunning('c')).toBe(true)
    gate.resolve()
    expect(await first).toBe('first')
    expect(await second).toBe('second')
    // The newer start aborted the older one, and waited for it to finish writing before it began.
    expect(order).toEqual(['first starts', 'first ends aborted', 'second starts'])
    expect(host.isRunning('c')).toBe(false)
  })

  it('a turn stopped while it waits never starts', async () => {
    const host = new RunHost(new Map())
    const gate = later()
    const first = host.start(
      'c',
      () => gate.promise.then(() => 'first'),
      () => 'first queued'
    )
    await new Promise((r) => setTimeout(r, 0)) // the first has started
    let ran = false
    const second = host.start(
      'c',
      async () => {
        ran = true
        return 'second'
      },
      () => 'second queued'
    )
    const stopped = host.cancel('c')
    gate.resolve()
    await stopped
    expect(await first).toBe('first')
    expect(await second).toBe('second queued')
    expect(ran).toBe(false)
  })

  it('counts and stops the lanes registered under a chat', async () => {
    const controllers = new Map<string, AbortController>()
    const host = new RunHost(controllers)
    const lane = new AbortController()
    controllers.set('c:lane-1', lane)
    expect(host.isRunning('c')).toBe(true)
    expect(host.isRunning('other')).toBe(false)
    await host.cancel('c')
    expect(lane.signal.aborted).toBe(true)
    expect(host.isRunning('c')).toBe(false)
  })

  it('hands a driven chat over through its driver’s own operations, and says when the driver changes', async () => {
    const changes: Array<[string, unknown]> = []
    const controllers = new Map<string, AbortController>()
    const host = new RunHost(controllers, (chatId, driver) => changes.push([chatId, driver]))
    expect(await host.takeOver('c')).toBe(false)
    let handed = 0
    let stopped = 0
    host.setDriver('c', {
      kind: 'batch',
      id: 'r1',
      label: 'run “Herbst”',
      takeOver: async () => void handed++,
      stop: async () => void stopped++
    })
    expect(host.driverOf('c')).toEqual({ kind: 'batch', id: 'r1', label: 'run “Herbst”' })
    // Stop on a driven chat is the driver's: its run controller is left to the driver.
    const run = new AbortController()
    controllers.set('c', run)
    await host.stop('c')
    expect(stopped).toBe(1)
    expect(run.signal.aborted).toBe(false)
    expect(await host.takeOver('c')).toBe(true)
    expect(handed).toBe(1)
    host.setDriver('c', null)
    expect(host.driverOf('c')).toBeNull()
    await host.stop('c')
    expect(run.signal.aborted).toBe(true)
    expect(changes).toEqual([
      ['c', { kind: 'batch', id: 'r1', label: 'run “Herbst”' }],
      ['c', null]
    ])
  })
})
