import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import type { ChatTurnContext, ChatTurnRequest, ChatTurnResult } from '../ai/chatTurn'
import type { ToolCtx } from '../ai/tools'
import { poolWorld } from './test/poolWorld'

/**
 * A batch run with several workers, against a scripted backend that keeps the records as the real one
 * does; each chat turn is a script that plays one product's worker. What has to hold: the budget and the
 * provider's trouble act across all workers; Take over drains one product and hands its model over while
 * the others go on; Pause, Stop now and Cancel remaining do what they say; and after a restart nothing
 * starts without a click.
 */
const settings = {
  orchestrationEnabled: true,
  productPhotosEnabled: true,
  model: '',
  webSearchEnabled: false
}
vi.mock('../settings', () => ({ getSettings: () => settings }))
vi.mock('../ipc/shared', () => ({ modelForActive: () => '' }))
vi.mock('../ai/providers/state', () => ({
  getActiveProvider: () => 'anthropic',
  runWithProvider: async (_p: string, fn: () => Promise<unknown>) => fn()
}))
const handlers = new Map<string, (...args: unknown[]) => unknown>()
vi.mock('electron', () => ({
  ipcMain: { handle: (channel: string, fn: (...args: unknown[]) => unknown) => handlers.set(channel, fn) },
  app: { getPath: () => '/nonexistent' }
}))
type Script = (
  req: ChatTurnRequest,
  controller: AbortController,
  ctx: ChatTurnContext
) => Promise<ChatTurnResult>
const turn: { script: Script; started: string[]; open: number; most: number } = {
  script: async () => ({ ok: true, persisted: true }),
  started: [],
  open: 0,
  most: 0
}
vi.mock('../ai/chatTurn', () => ({
  runChatTurn: async (req: ChatTurnRequest, controller: AbortController, ctx: ChatTurnContext) => {
    turn.started.push(req.chatId)
    turn.most = Math.max(turn.most, ++turn.open)
    try {
      return await turn.script(req, controller, ctx)
    } finally {
      turn.open--
    }
  }
}))
const gated: string[] = []
vi.mock('./gates', () => ({
  runGates: async (o: { database: string }) => {
    gated.push(o.database)
    return { passed: true, first: null, gates: [] }
  }
}))

const { RunHost } = await import('../ai/runHost')
const admission = await import('../ai/providers/admission')
const { activeRunId, cancelRun, liveRun, pauseRun, retryInRun, startRun, stopRun } = await import(
  './scheduler'
)
const { registerRunIpc } = await import('./runIpc')

const answered = (cost = 0.2): ChatTurnResult =>
  ({ ok: true, persisted: true, result: { outcome: 'answered', cost } }) as unknown as ChatTurnResult
const stopped = (): ChatTurnResult =>
  ({ ok: true, persisted: true, result: { outcome: 'cancelled', cost: 0 } }) as unknown as ChatTurnResult

async function finish(ctx: ChatTurnContext, db: string): Promise<void> {
  await ctx.policy!.tools!.orchestration.run(
    { action: 'finish', status: 'done', summary: 'Built.', self_score: 60, concerns: [] },
    { activeDb: db } as unknown as ToolCtx
  )
}

/** A gate the test opens per chat: the turn waits on it, or ends when it is aborted. */
const gates = new Map<string, () => void>()
const waitFor = (chatId: string, controller: AbortController): Promise<'go' | 'aborted'> =>
  new Promise((resolve) => {
    gates.set(chatId, () => resolve('go'))
    controller.signal.addEventListener('abort', () => resolve('aborted'))
  })
const open = (chatId: string): void => gates.get(chatId)?.()

/** The usual worker: books a request, waits for its gate, then finishes with done. */
const worker =
  (cost = 0.3): Script =>
  async (req, controller, ctx) => {
    ctx.recordUsage?.('m', { cost, requestId: `${req.chatId}-r1` }, 'main')
    if ((await waitFor(req.chatId, controller)) === 'aborted') return stopped()
    await finish(ctx, req.activeDb ?? '')
    return answered(cost)
  }

let host: InstanceType<typeof RunHost>
const start = (api: ReturnType<typeof poolWorld>['api']): Promise<string | null> =>
  startRun(
    {
      apiRequest: api,
      host,
      emit: () => {},
      recordUsage: () => {},
      getSkills: async () => [],
      notify: () => {}
    },
    'run-1'
  )
const settled = (): Promise<void> => vi.waitFor(() => expect(activeRunId()).toBeNull())
const turnsOpen = (n: number): Promise<void> => vi.waitFor(() => expect(turn.open).toBe(n))

beforeEach(() => {
  settings.orchestrationEnabled = true
  turn.started = []
  turn.open = 0
  turn.most = 0
  turn.script = worker()
  gated.length = 0
  gates.clear()
  admission._resetAdmissionForTests()
  host = new RunHost(new Map())
})

// A test that failed mid-run must not leave its run working into the next one.
afterEach(async () => {
  const left = activeRunId()
  if (left) await stopRun(left)
})

describe('a batch run with several workers', () => {
  it('builds products side by side and gives the workspace back after the last', async () => {
    const { w, api } = poolWorld({ products: 3, workers: 3 })
    expect(await start(api)).toBeNull()
    await turnsOpen(3)
    // The run's provider admits the main loop and two research legs per worker while it works.
    expect(admission.admissionState('anthropic').limit).toBe(9)
    for (const chat of [...turn.started]) open(chat)
    await settled()
    expect(w.tasks.map((t) => t.state)).toEqual(['finished', 'finished', 'finished'])
    expect(w.run.state).toBe('done')
    expect(w.held).toBeNull()
    expect(turn.most).toBe(3)
    expect(admission.admissionState('anthropic').limit).toBe(admission.DEFAULT_LIMIT)
    for (const chat of turn.started) expect(host.driverOf(chat)).toBeNull()
    // Every request was booked into the run while the turns worked, once.
    expect(w.run.spent).toBeCloseTo(0.9)
  })

  it('hands a worker the saved photo of its own product, and its reviewer the word that there is one', async () => {
    const { w, api } = poolWorld({ products: 2, workers: 1, photo: true })
    const got: [boolean, boolean][] = []
    turn.script = async (req, _c, ctx) => {
      const frame = (ctx.policy?.reviewFrame as { text: string } | undefined)?.text ?? ''
      got.push([req.photo?.data_b64 === '/9j/', frame.includes("the product's photo")])
      await finish(ctx, req.activeDb!)
      return answered()
    }
    expect(await start(api)).toBeNull()
    await settled()
    expect(w.run.state).toBe('done')
    expect(got).toEqual([
      [true, true],
      [false, false]
    ])
  })

  it('holds the budget across workers: an attempt starts only when the others leave room for it', async () => {
    // Each attempt holds back its cap ($1) and a surcharge ($0.10): two fit in $2.50, the third waits.
    const { w, api } = poolWorld({ products: 3, workers: 3, budget: 2.5, cap: 1 })
    turn.script = worker(0.03)
    await start(api)
    await turnsOpen(2)
    expect(liveRun()?.budget).toMatchObject({ usd: 2.5, surcharge: 0.1 })
    await vi.waitFor(() => expect(liveRun()?.waitingForBudget).toEqual(['P3']))
    expect(liveRun()?.budget.heldBack).toBeCloseTo(2 * 1.1 - 0.06)
    expect(turn.started).toHaveLength(2)
    open(turn.started[0])
    await vi.waitFor(() => expect(turn.started).toHaveLength(3))
    expect(liveRun()?.waitingForBudget).toEqual([])
    for (const chat of turn.started) open(chat)
    await settled()
    expect(turn.most).toBe(2)
    expect(w.tasks.every((t) => t.state === 'finished')).toBe(true)
  })

  it('products waiting for budget wait: they are not passed from worker to worker meanwhile', async () => {
    const { w, api, seen } = poolWorld({ products: 4, workers: 4, budget: 2.5, cap: 1 })
    turn.script = worker(0.03)
    await start(api)
    await turnsOpen(2)
    await new Promise((resolve) => setTimeout(resolve, 50))
    // Two products are being built and two wait; none of them was briefed twice in the meantime.
    expect(seen.filter((s) => s.path.endsWith('/briefing')).length).toBeLessThanOrEqual(4)
    while (activeRunId()) {
      for (const chat of turn.started) open(chat)
      await new Promise((resolve) => setTimeout(resolve, 5))
    }
    expect(w.tasks.every((t) => t.state === 'finished')).toBe(true)
  })

  it('stops every turn at once when what is spent reaches the budget', async () => {
    const { w, api } = poolWorld({ products: 3, workers: 2, budget: 2.5, cap: 1.1 })
    let booked = 0
    turn.script = async (req, controller, ctx) => {
      // The second worker's request crosses the line: both turns stop, mid-way.
      ctx.recordUsage?.('m', { cost: 0.6, requestId: `${req.chatId}-r1` }, 'main')
      if (++booked === 2) ctx.recordUsage?.('m', { cost: 1.4, requestId: `${req.chatId}-r2` }, 'research')
      return (await waitFor(req.chatId, controller)) === 'aborted' ? stopped() : answered()
    }
    await start(api)
    await settled()
    expect(w.run.state).toBe('interrupted')
    expect(w.run.rule).toBe('budget')
    expect(w.run.note).toContain('spent its budget of $2.50')
    expect(w.tasks.map((t) => t.state)).toEqual(['interrupted', 'interrupted', 'interrupted'])
    expect(turn.started).toHaveLength(2)
    expect(gated).toEqual([])
  })

  it('pauses before anything is spent when the budget cannot hold a single product', async () => {
    const { w, api } = poolWorld({ products: 2, workers: 2, budget: 1.05, cap: 1 })
    await start(api)
    await settled()
    expect(turn.started).toEqual([])
    expect(w.run.rule).toBe('budget')
    expect(w.run.note).toContain('cannot hold another product')
    expect(w.tasks.every((t) => t.state === 'interrupted' && t.attempts.length === 0)).toBe(true)
  })

  it('a provider failure pauses the whole run and is not one of the worker’s tries', async () => {
    const { w, task, api } = poolWorld({ products: 3, workers: 2 })
    turn.script = async (req, controller, ctx) => {
      if (req.chatId === 'chat-P1') {
        await turnsOpen(2)
        return {
          ok: false,
          persisted: true,
          result: {
            outcome: 'error',
            errorCode: 'http',
            errorStatus: 529,
            error: '529 — Anthropic is overloaded'
          }
        } as unknown as ChatTurnResult
      }
      return worker()(req, controller, ctx)
    }
    await start(api)
    await vi.waitFor(() => expect(liveRun()?.phase).toBe('pausing'))
    // The other worker's attempt ends with its checks; no third product starts.
    open('chat-P2')
    await settled()
    expect(w.run.state).toBe('interrupted')
    expect(w.run.rule).toBe('provider')
    expect(w.run.note).toContain('529 — Anthropic is overloaded')
    expect(task('t-1').state).toBe('interrupted')
    expect(w.attempts[task('t-1').attempts[0]].outcome).toBe('provider')
    expect(task('t-2').state).toBe('finished')
    expect(task('t-3').attempts).toEqual([])
  })

  it('each overload of the provider takes a worker away, and the third within five minutes pauses', async () => {
    const { w, api } = poolWorld({ products: 4, workers: 3 })
    await start(api)
    await turnsOpen(3)
    const episode = async (): Promise<void> => {
      admission.overloaded('anthropic', 'busy', 1, 'HTTP 529')
      await new Promise((resolve) => setTimeout(resolve, 5))
    }
    await episode()
    expect(liveRun()?.workers).toEqual({ started: 3, now: 2 })
    await episode()
    expect(liveRun()?.workers.now).toBe(1)
    await episode()
    expect(liveRun()?.phase).toBe('pausing')
    for (const chat of [...turn.started]) open(chat)
    await settled()
    expect(w.run.rule).toBe('provider')
    expect(w.run.note).toContain('overloaded 3 times within five minutes (last: HTTP 529)')
    expect(turn.started).toHaveLength(3)
  })

  it('Take over drains one product and hands its model over while the other workers go on', async () => {
    const { w, task, chatOf, api, seen } = poolWorld({ products: 2, workers: 2 })
    await start(api)
    await turnsOpen(2)
    expect(await host.takeOver(chatOf('P1'))).toBe(true)
    // Resolved once the model is the person's: the attempt ended first, then the task, then the model.
    expect(task('t-1').state).toBe('taken_over')
    expect(w.handedOver).toEqual([task('t-1').binding?.database])
    expect(host.driverOf(chatOf('P1'))).toBeNull()
    // The other product still works, and the run still holds the workspace for it.
    expect(turn.open).toBe(1)
    expect(w.held).toBe('tok')
    expect(host.driverOf(chatOf('P2'))).not.toBeNull()
    open(chatOf('P2'))
    await settled()
    expect(task('t-2').state).toBe('finished')
    expect(w.run.state).toBe('done')
    const paths = seen.map((s) => s.path)
    expect(paths.indexOf(`/api/v1/orchestration/attempts/${task('t-1').attempts[0]}/end`)).toBeLessThan(
      paths.indexOf('/api/v1/reservation/hand-over')
    )
  })

  it('a product tried again while the run works is taken by a worker that had nothing left to do', async () => {
    const { w, task, chatOf, api } = poolWorld({ products: 3, workers: 2 })
    // Its model could not be made: no attempt, and a person has to look.
    task('t-3').state = 'needs_attention'
    await start(api)
    await turnsOpen(2)
    open(chatOf('P1'))
    await vi.waitFor(() => expect(task('t-1').state).toBe('finished'))
    expect(await retryInRun('another run', 't-3')).toBe(false)
    expect(await retryInRun('run-1', 't-3')).toBe(true)
    // Beside the product still being built, not after it.
    await turnsOpen(2)
    open(chatOf('P2'))
    open(chatOf('P3'))
    await settled()
    expect(task('t-3').state).toBe('finished')
    expect(w.run.state).toBe('done')
  })

  it('a product’s own Stop pauses that product alone; the run then waits for it', async () => {
    const { w, task, chatOf, api } = poolWorld({ products: 2, workers: 2 })
    await start(api)
    await turnsOpen(2)
    await host.stop(chatOf('P1'))
    expect(task('t-1').state).toBe('interrupted')
    expect(turn.open).toBe(1)
    open(chatOf('P2'))
    await settled()
    expect(task('t-2').state).toBe('finished')
    expect(w.run.state).toBe('interrupted')
    expect(w.run.rule).toBe('user')
  })

  it('Pause starts no new attempt and lets the one in flight end with its checks', async () => {
    const { w, task, chatOf, api } = poolWorld({ products: 3, workers: 1 })
    await start(api)
    await turnsOpen(1)
    expect(pauseRun('run-1')).toBe(true)
    expect(liveRun()?.phase).toBe('pausing')
    open(chatOf('P1'))
    await settled()
    expect(task('t-1').state).toBe('finished')
    expect(gated).toHaveLength(1)
    expect([task('t-2').state, task('t-3').state]).toEqual(['interrupted', 'interrupted'])
    expect(w.run).toMatchObject({ state: 'interrupted', rule: 'user', note: 'Paused by you.' })
    expect(turn.started).toHaveLength(1)
  })

  it('Cancel remaining cancels what waits and lets the product in hand end', async () => {
    const { w, task, chatOf, api } = poolWorld({ products: 3, workers: 1 })
    await start(api)
    await turnsOpen(1)
    expect(await cancelRun('run-1')).toBe(true)
    expect([task('t-2').state, task('t-3').state]).toEqual(['cancelled', 'cancelled'])
    open(chatOf('P1'))
    await settled()
    expect(task('t-1').state).toBe('finished')
    expect(w.run.state).toBe('cancelled')
  })

  it('Cancel remaining while a product is provisioned leaves it cancelled, not waiting in an ended run', async () => {
    const { w, task, api } = poolWorld({ products: 2, workers: 1 })
    let go = (): void => {}
    const held = new Promise<void>((resolve) => (go = resolve))
    const slow: typeof api = async (method, path, body, headers) => {
      if (path.endsWith('/tasks/t-1/briefing')) await held
      return api(method, path, body, headers)
    }
    await start(slow)
    await vi.waitFor(() => expect(task('t-1').state).toBe('provisioning'))
    expect(await cancelRun('run-1')).toBe(true)
    go()
    await settled()
    expect(task('t-1')).toMatchObject({ state: 'cancelled', attempts: [] })
    expect(w.run.state).toBe('cancelled')
  })

  it('a product sent back to the queue is taken again only once its worker has let go of it', async () => {
    const { task, chatOf, api } = poolWorld({ products: 2, workers: 2 })
    // The answer that sends P1 back to the queue is late: the queue has it before its worker knows.
    let letGo = (): void => {}
    const late = new Promise<void>((resolve) => (letGo = resolve))
    let answers = 0
    const slow: typeof api = async (method, path, body, headers) => {
      const res = await api(method, path, body, headers)
      if (path.endsWith('/tasks/t-1/after-turn') && answers++ === 0) await late
      return res
    }
    let first = true
    turn.script = async (req, controller, ctx) => {
      // P1's first attempt ends without finish, so it goes back to the queue.
      if (req.chatId === chatOf('P1') && first) return ((first = false), answered())
      return worker()(req, controller, ctx)
    }
    const startsOf = (chat: string): number => turn.started.filter((c) => c === chat).length
    await start(slow)
    await vi.waitFor(() => expect(task('t-1').state).toBe('queued'))
    await turnsOpen(1)
    // P2's worker is free and takes the next product: P1, which its first worker still holds.
    open(chatOf('P2'))
    await vi.waitFor(() => expect(task('t-2').state).toBe('finished'))
    await vi.waitFor(() => expect(task('t-1').state).toBe('provisioning'))
    await new Promise((resolve) => setTimeout(resolve, 20))
    expect(startsOf(chatOf('P1'))).toBe(1)
    letGo()
    await vi.waitFor(() => expect(startsOf(chatOf('P1'))).toBe(2))
    // One worker has it: its chat is driven, the board lists it once.
    expect(host.driverOf(chatOf('P1'))).not.toBeNull()
    expect(liveRun()?.products.map((p) => p.taskId)).toEqual(['t-1'])
    open(chatOf('P1'))
    await settled()
    expect(task('t-1').state).toBe('finished')
  })

  it('a worker an overload retires leaves nothing behind: another takes what comes back to the queue', async () => {
    const { w, task, chatOf, api } = poolWorld({ products: 2, workers: 2 })
    let first = true
    turn.script = async (req, controller, ctx) => {
      if (req.chatId === chatOf('P2') && first) {
        first = false
        // Its first attempt ends without finish, after the overload took its worker's slot away.
        return (await waitFor(req.chatId, controller)) === 'aborted' ? stopped() : answered()
      }
      return worker()(req, controller, ctx)
    }
    await start(api)
    await turnsOpen(2)
    admission.overloaded('anthropic', 'busy', 1, 'HTTP 529')
    await vi.waitFor(() => expect(liveRun()?.workers.now).toBe(1))
    // P1's worker finds the queue empty while P2 is still in hand ...
    open(chatOf('P1'))
    await vi.waitFor(() => expect(task('t-1').state).toBe('finished'))
    // ... and P2 comes back to it once its own worker, retired by the overload, has let go.
    open(chatOf('P2'))
    await vi.waitFor(() => expect(turn.started.filter((c) => c === chatOf('P2'))).toHaveLength(2))
    open(chatOf('P2'))
    await settled()
    expect(task('t-2').state).toBe('finished')
    expect(w.run.state).toBe('done')
  })

  it('pauses when the run’s records say so, after the product that tipped them', async () => {
    const { w, chatOf, api } = poolWorld({ products: 3, workers: 1 })
    w.healthPause = { rule: 'family_red', key: 'family_red:Shampoo', note: '4 of the first 5 products …' }
    await start(api)
    await turnsOpen(1)
    open(chatOf('P1'))
    await settled()
    expect(w.run).toMatchObject({ state: 'interrupted', rule: 'family_red' })
    expect(turn.started).toHaveLength(1)
  })
})

describe('the window’s handle on runs', () => {
  it('after a restart nothing starts without Resume: the backend start only marks runs interrupted', async () => {
    const { api, seen } = poolWorld({ products: 2 })
    const sweep: string[] = []
    const ipc = registerRunIpc(
      {
        apiRequest: async (
          method: string,
          path: string,
          body?: unknown,
          headers?: Record<string, string>
        ) => {
          if (path.endsWith('/runs/sweep')) {
            sweep.push(method)
            return { status: 200, body: { tasks: 0, runs: 1 } }
          }
          return api(method, path, body, headers)
        },
        getWindow: () => null
      } as unknown as Parameters<typeof registerRunIpc>[0],
      host
    )
    await ipc.onBackendReady()
    expect(sweep).toEqual(['POST'])
    expect(seen).toEqual([])
    expect(activeRunId()).toBeNull()
  })

  it('names the largest possible overrun before a run starts', async () => {
    const answers: Record<string, unknown> = {
      '/api/v1/orchestration/portfolios/pf/profile': {
        body: { concurrency: 4, budget_usd: 50, cost_cap_per_product_usd: { pilot: 4 } }
      },
      '/api/v1/orchestration/portfolios/pf/runs': {
        runs: [],
        dearest_request_usd: 0.31,
        ledger_requests: 40
      },
      '/api/v1/orchestration/portfolios/pf/runs/plan': {
        pilots: [
          { product_id: 'p0', product: 'Shampoo Repair', family: 'Shampoo', reason: 'Most complete.' }
        ],
        followers: 11
      }
    }
    const ids = (n: number): string[] => Array.from({ length: n }, (_, i) => `p${i}`)
    registerRunIpc(
      {
        apiRequest: async (_m: string, path: string) => ({ status: 200, body: answers[path] }),
        getWindow: () => null
      } as unknown as Parameters<typeof registerRunIpc>[0],
      host
    )
    const preview = await handlers.get('orchestration:run:preview')!(null, 'pf', ids(12))
    // Four at a time, each holding back three requests as dear as the dearest so far.
    expect(preview).toMatchObject({
      workers: 4,
      budgetUsd: 50,
      capUsd: 4,
      surchargeUsd: 0.93,
      overrunUsd: 3.72,
      followers: 11,
      followerCapUsd: 4
    })
    expect((preview as { pilots: unknown[] }).pilots).toHaveLength(1)
    // Fewer products than workers: only as many work at once.
    expect(await handlers.get('orchestration:run:preview')!(null, 'pf', ids(2))).toMatchObject({
      workers: 2,
      overrunUsd: 1.86
    })
  })

  it('plans and starts a run with the pilots a person chose, and counts only the products it takes', async () => {
    const sent: Array<[string, unknown]> = []
    let leftOut = 2
    registerRunIpc(
      {
        apiRequest: async (method: string, path: string, body?: unknown) => {
          if (method === 'POST') sent.push([path.split('/pf/')[1], body])
          if (path.endsWith('/runs/plan'))
            return {
              status: 200,
              body: { pilots: [], followers: 1, left_out: leftOut, families: [], max_pilots: 3 }
            }
          if (path.endsWith('/profile'))
            return { status: 200, body: { body: { background: { database: 'bg' }, methods: [['m']] } } }
          if (method === 'POST') return { status: 409, body: { error: { message: 'Refused.' } } }
          return { status: 200, body: { runs: [], dearest_request_usd: 0, ledger_requests: 0 } }
        },
        getWindow: () => null
      } as unknown as Parameters<typeof registerRunIpc>[0],
      host
    )
    const chosen = [{ family: 'Shampoo', product_ids: ['p2'] }]
    const preview = handlers.get('orchestration:run:preview')!
    expect(await preview(null, 'pf', ['p0', 'p1', 'p2'], [...chosen, { family: 3 }])).toMatchObject({
      products: 1,
      leftOut: 2,
      maxPilots: 3
    })
    expect(
      await handlers.get('orchestration:run:start')!(null, 'pf', ['p2'], chosen, {
        products: 1,
        pilots: ['p2']
      })
    ).toMatchObject({
      error: expect.stringContaining('Refused.')
    })
    expect(sent).toEqual([
      ['runs/plan', { product_ids: ['p0', 'p1', 'p2'], pilots: chosen }],
      ['runs', { product_ids: ['p2'], pilots: chosen, shown: { products: 1, pilots: ['p2'] } }]
    ])
    leftOut = 3
    expect(await preview(null, 'pf', ['p0', 'p1', 'p2'])).toMatchObject({
      error: expect.stringContaining('None of the selected products can be built now')
    })
  })

  it('sends every decision of a release, and starts only a run that goes on by it', async () => {
    const { api, seen } = poolWorld({ products: 1 })
    const sent: unknown[] = []
    const tokens: Array<string | undefined> = []
    let state = 'interrupted'
    registerRunIpc(
      {
        apiRequest: async (
          method: string,
          path: string,
          body?: unknown,
          headers?: Record<string, string>
        ) => {
          if (!path.endsWith('/release')) return api(method, path, body, headers)
          sent.push(body)
          tokens.push(headers?.['X-Prism-Reservation'])
          return { status: 200, body: { state, released: [], left_out: [] } }
        },
        getWindow: () => null
      } as unknown as Parameters<typeof registerRunIpc>[0],
      host
    )
    const decisions = Array.from({ length: 700 }, (_, i) => ({ family: `F${i}`, release: false }))
    const release = handlers.get('orchestration:run:release')!
    // Paused for something else: the release is recorded, and nothing starts.
    expect(await release(null, 'run-1', decisions)).toEqual({ runId: 'run-1' })
    expect((sent[0] as { decisions: unknown[] }).decisions).toHaveLength(700)
    expect(activeRunId()).toBeNull()
    expect(seen).toEqual([])
    state = 'running'
    expect(await release(null, 'run-1', decisions.slice(0, 1))).toEqual({ runId: 'run-1' })
    expect(activeRunId()).toBe('run-1')
    // While it works, a decision goes out under the run's own hold on the workspace, and a pilot sent back stays that.
    const revise = [{ task_id: 't-1', note: 'The bottle is PET.' }]
    expect(await release(null, 'run-1', [{ family: 'F1', revise }])).toEqual({ runId: 'run-1' })
    expect(sent.at(-1)).toEqual({ decisions: [{ family: 'F1', revise }] })
    expect(tokens[0]).toBeUndefined()
    expect(tokens.at(-1)).toBeTruthy()
    await stopRun('run-1')
  })
})
