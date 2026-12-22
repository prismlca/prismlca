import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * The pre-check as the page reaches it, the provider replaced by a fake answer: nothing goes out while the mode is
 * off or before the second click, one request per model, each booked with the order, the spend stops the next one,
 * and a model that changed or an unreadable reply costs only its own verdicts.
 */
type Handler = (...args: unknown[]) => unknown
const handlers = new Map<string, Handler>()
vi.mock('electron', () => ({
  ipcMain: { handle: (channel: string, fn: Handler) => handlers.set(channel, fn) }
}))
const stored = { orchestrationEnabled: true, reviewModel: '', maxTokens: 30_000, maxCostUsd: 0 }
vi.mock('../settings', () => ({ getSettings: () => stored }))
vi.mock('../ai/usage', () => ({ recordUsage: () => {} }))
vi.mock('../ai/roleDefaults', () => ({ providerDefaults: () => ({ review: 'default/reviewer' }) }))
vi.mock('../ipc/shared', () => ({ modelForActive: (id?: string) => id ?? '' }))
vi.mock('./pricing', async (actual) => ({
  ...(await actual<typeof import('./pricing')>()),
  priceOf: async () => ({ input: 2, output: 10 }),
  modelLabel: (id: string) => id
}))

type Opts = {
  model: string
  messages: { content: string }[]
  signal: AbortSignal
  budget: AbortSignal
  onCost: (model: string, sample: unknown) => void
  onFinish: () => void
}
const asked: Opts[] = []
let answer: (o: Opts, n: number) => string | Promise<string>
vi.mock('../ai/stream', () => ({
  collectText: async (o: Opts) => {
    asked.push(o)
    const n = asked.length
    const text = await answer(o, n)
    o.onCost(o.model, { cost: 0.5, prompt: 100, completion: 10, requestId: `gen-${n}` })
    o.onFinish()
    return text
  }
}))

const { registerPrecheckIpc, precheckRunning } = await import('./precheck')
const { answersFrom, precheckMessage } = await import('./precheckPrompt')
const { getActiveProvider, setActiveProvider } = await import('../ai/providers/state')
const { orchestrationSwitched } = await import('./runs')

const dossier = (id: string) => ({
  product_id: id,
  fingerprint: `fp-${id}`,
  revision: `rev-${id}`,
  family: 'Shampoo',
  model: `Model ${id}`,
  product: { name: `Product ${id}` },
  parameters: [
    { name: 'cap_mass', amount: 0.004, unit: 'kg', formula: null, description: 'Cap.\n[A-1] assumed' }
  ],
  processes: [
    {
      name: 'Bottle',
      unit: 'unit',
      product: 'bottle',
      location: 'DE',
      comment: null,
      tags: ['phase: packaging'],
      exchanges: [
        {
          type: 'technosphere',
          amount: 0.004,
          unit: 'kg',
          formula: 'cap_mass',
          name: 'market for caps',
          product: 'cap',
          location: 'GLO',
          code: 'c0de',
          tags: [],
          comment: 'PE cap'
        }
      ]
    }
  ],
  cut: false,
  entries: [{ id: 'K-0001', version: 2, topic: 'Cap material', statement: 'Caps are PP.' }]
})

const reply = (result: string): string =>
  `{"answers":[{"id":"K-0001","reason":"Because.","result":"${result}"}]}`

describe('the pre-check of a knowledge re-check', () => {
  const calls: { method: string; path: string; body?: unknown; headers?: Record<string, string> }[] = []
  let workspace = 'Main'
  let products: string[]
  let review: string
  const refuse = new Map<string, { status: number; code: string }>()
  const saved = (): string[] =>
    calls.filter((c) => c.method === 'POST' && /precheck\/p\d+$/.test(c.path)).map((c) => c.path.slice(-2))
  const run = (channel: string): Promise<Record<string, unknown>> =>
    Promise.resolve(handlers.get(channel)!({}, 'wo1')) as Promise<Record<string, unknown>>

  beforeEach(() => {
    calls.length = 0
    asked.length = 0
    refuse.clear()
    products = ['p1', 'p2', 'p3', 'p4', 'p5']
    review = ''
    workspace = 'Main'
    setActiveProvider('openrouter')
    answer = () => reply('satisfied')
    Object.assign(stored, { orchestrationEnabled: true, reviewModel: '', maxCostUsd: 0 })
    registerPrecheckIpc({
      getWindow: () => null,
      apiRequest: async (method: string, path: string, body?: unknown, headers?: Record<string, string>) => {
        if (path.endsWith('/system/info'))
          return { status: 200, body: { current_project: { name: workspace } } }
        calls.push({ method, path, body, headers })
        const home = headers?.['X-Prism-Project']
        if (home && home !== workspace)
          return { status: 409, body: { error: { message: 'Another workspace.' } } }
        const no = refuse.get(`${method} ${path.split('/precheck')[1] ?? ''}`)
        if (no) return { status: no.status, body: { error: { message: 'Refused.', code: no.code } } }
        if (path.endsWith('/profile')) return { status: 200, body: { body: { roles: { review } } } }
        if (path.endsWith('/precheck')) return { status: 200, body: { portfolio_id: 'pf', products } }
        const id = /precheck\/(p\d+)$/.exec(path)?.[1]
        return { status: 200, body: method === 'GET' && id ? dossier(id) : {} }
      }
    } as never)
  })

  it('asks nothing while the mode is off, and an estimate sends no request', async () => {
    stored.orchestrationEnabled = false
    expect((await run('orchestration:precheck')).error).toContain('switched off')
    expect((await run('orchestration:precheck:estimate')).error).toContain('switched off')
    expect(calls).toEqual([])
    stored.orchestrationEnabled = true
    const e = await run('orchestration:precheck:estimate')
    expect(e).toMatchObject({ targets: 5, modelLabel: 'default/reviewer' })
    expect((e.usd as { low: number; high: number }).high).toBeGreaterThan((e.usd as { low: number }).low)
    expect(asked).toHaveLength(0)
  })

  it('asks about one model per request, keeps each verdict and books each request', async () => {
    review = 'profile/reviewer'
    const out = await run('orchestration:precheck')
    expect(out).toEqual({ orderId: 'wo1', done: 5, total: 5, spentUsd: 2.5 })
    expect(asked.map((a) => a.model)).toEqual(Array(5).fill('profile/reviewer'))
    expect(saved().sort()).toEqual(products)
    expect(calls.find((c) => c.path.endsWith('/precheck/p1') && c.method === 'POST')?.body).toEqual({
      fingerprint: 'fp-p1',
      revision: 'rev-p1',
      family: 'Shampoo',
      model: 'profile/reviewer',
      cut: false,
      answers: [{ id: 'K-0001', version: 2, result: 'satisfied', reason: 'Because.' }]
    })
    const booked = calls.filter((c) => c.path.endsWith('/precheck/book')).map((c) => c.body)
    expect(booked).toHaveLength(5)
    expect(booked[0]).toMatchObject({ request_id: 'gen-1', cost_usd: 0.5, prompt: 100, completion: 10 })
    expect(precheckRunning()).toBe(false)
  })

  it('stops asking at the cost limit and keeps what was answered', async () => {
    stored.maxCostUsd = 1
    const out = await run('orchestration:precheck')
    // Three in flight when the second one trips it; none starts after.
    expect(asked).toHaveLength(3)
    expect(saved()).toHaveLength(3)
    expect(out.error).toContain('Stopped at the cost limit of $1.00')
    expect(out.error).toContain('3 of 5 models')
  })

  it('leaves out a model that changed and one without a usable answer, and goes on', async () => {
    refuse.set('GET /p2', { status: 409, code: 'dry_run_outdated' })
    answer = (o) => (o.messages[1].content.includes('Model p3') ? 'I cannot say.' : reply('needs_work'))
    const out = await run('orchestration:precheck')
    expect(saved().sort()).toEqual(['p1', 'p4', 'p5'])
    expect(out.error).toContain('1 changed since the dry run')
    expect(out.error).toContain('1 got no usable answer')
  })

  it('ends on a provider error, on a request that cannot be booked, and when stopped or switched off', async () => {
    answer = () => Promise.reject(new Error('Out of credit.'))
    expect((await run('orchestration:precheck')).error).toContain('Out of credit.')
    expect(asked.length).toBeLessThanOrEqual(3)

    answer = () => reply('satisfied')
    refuse.set('POST /book', { status: 500, code: 'x' })
    expect((await run('orchestration:precheck')).error).toContain('could not be booked')
    refuse.clear()

    // Of the requests in flight one ends the run: a second timer would reach into the next one.
    const untilAborted = (then: () => void) => {
      let once = false
      return (o: Opts) =>
        new Promise<string>((_, no) => {
          o.signal.addEventListener('abort', () => no(new Error('aborted')))
          if (!once) setTimeout(then)
          once = true
        })
    }
    answer = untilAborted(() => handlers.get('orchestration:precheck:stop')!())
    expect((await run('orchestration:precheck')).error).toContain('Stopped by you.')
    answer = untilAborted(() => orchestrationSwitched(false))
    expect((await run('orchestration:precheck')).error).toContain('switched off')
  })

  it('stays with the workspace and the provider it started with', async () => {
    const providers: string[] = []
    answer = (_o, n) => {
      if (n === 1) setActiveProvider('anthropic')
      providers.push(getActiveProvider())
      return reply('satisfied')
    }
    await run('orchestration:precheck')
    expect(providers).toEqual(Array(5).fill('openrouter'))
    expect(calls.every((c) => c.headers?.['X-Prism-Project'] === 'Main')).toBe(true)

    calls.length = 0
    answer = () => {
      workspace = 'Other'
      return reply('satisfied')
    }
    const out = await run('orchestration:precheck')
    expect(out).toMatchObject({ done: 0 })
    expect(out.error).toContain('Another workspace.')
  })

  it('shows the model its values, datasets, comments and entries on lines of their own', () => {
    const text = precheckMessage({ ...dossier('p1'), cut: true })
    expect(text).toContain('- cap_mass = 0.004 kg — Cap. [A-1] assumed')
    expect(text).toContain('Process: Bottle [DE], per unit of bottle {phase: packaging}')
    expect(text).toContain('- input: 0.004 kg (= cap_mass) of market for caps, cap [GLO] (c0de) — PE cap')
    expect(text).toContain('- K-0001 (v2) Cap material: Caps are PP.')
    expect(text).toContain('processes are missing here')
  })

  it('takes answers only for the entries it sent, and none it was given twice differently', () => {
    const entries = [
      { id: 'K-0001', version: 2 },
      { id: 'K-0002', version: 1 }
    ]
    const text = JSON.stringify({
      answers: [
        { id: 'k-0001', result: 'satisfied', reason: 'a' },
        { id: 'K-0001', result: 'needs_work', reason: 'b' },
        { id: 'K-0009', result: 'satisfied' },
        { id: 'K-0002', result: 'maybe' }
      ]
    })
    expect(answersFrom(text, entries)).toEqual([
      { id: 'K-0001', version: 2, result: 'unclear', reason: expect.stringContaining('twice') }
    ])
    expect(answersFrom('{"answers":[]}', entries)).toBeNull()
    expect(answersFrom('nothing to see', entries)).toBeNull()
  })
})
