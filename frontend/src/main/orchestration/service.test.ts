import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * The orchestration mode's model calls as the page reaches them — registered against a fake ipcMain, the
 * model replaced by a fake batch. Under test: nothing reaches a provider or the backend while the mode is
 * off, batches are handed over as they finish, a switch turned off mid-run aborts the requests in flight
 * and stops the next, and the cost limit is handed to the transport as well as checked between batches.
 */
type Handler = (...args: unknown[]) => unknown
const handlers = new Map<string, Handler>()

vi.mock('electron', () => ({
  ipcMain: { handle: (channel: string, fn: Handler) => handlers.set(channel, fn) }
}))
const stored = { orchestrationEnabled: true, matchModel: '', maxTokens: 30_000, maxCostUsd: 0 }
vi.mock('../settings', () => ({ getSettings: () => stored }))
vi.mock('../ai/usage', () => ({ recordUsage: () => {} }))
vi.mock('../ai/models', () => ({ getModels: () => [] }))
vi.mock('../ai/client', () => ({ fetchPricing: async () => ({}), getApiKey: () => '' }))
vi.mock('../ai/directModels', () => ({ priceOn: () => null }))
vi.mock('../ai/providers/state', () => ({ getActiveProvider: () => 'openrouter' }))
vi.mock('../ai/roleDefaults', () => ({ providerDefaults: () => ({ match: 'default/model' }) }))
vi.mock('../ipc/shared', () => ({ modelForActive: (id?: string) => id ?? '' }))

type BatchOpts = {
  model: string
  signal?: AbortSignal
  budget?: AbortSignal
  onCost?: (model: string, sample: never) => void
}
const batches: { items: { product_id: string }[]; families: string[]; model: string }[] = []
/** `during` stands for the request: it may spend, wait for an abort, and say whether the answer was
 *  complete. */
const onBatch: {
  after?: (n: number) => void
  during?: (n: number, opts: BatchOpts) => boolean | Promise<boolean>
} = {}
vi.mock('./classifyPrompt', async (importActual) => {
  const actual = await importActual<typeof import('./classifyPrompt')>()
  return {
    ...actual,
    classifyBatch: async (items: { product_id: string }[], families: string[], opts: BatchOpts) => {
      batches.push({ items, families: [...families], model: opts.model })
      const n = batches.length
      await Promise.resolve()
      const complete = onBatch.during ? await onBatch.during(n, opts) : true
      onBatch.after?.(n)
      if (!complete) return { complete, decisions: [] }
      return {
        complete,
        decisions: items.map((it, i) => ({
          product_id: it.product_id,
          family: i === 0 ? null : `Family ${n}`,
          duplicate_of: null,
          note: ''
        }))
      }
    }
  }
})

const { registerOrchestrationIpc } = await import('./service')
const { orchestrationSwitched } = await import('./runs')

let category: string | null = null
const item = (i: number): unknown => ({
  product_id: `p${i}`,
  key: `K${i}`,
  name: `Product ${i}`,
  brand: null,
  category,
  size: null,
  description: null,
  ingredients: null,
  materials: null,
  packaging: null
})

describe('the orchestration model calls', () => {
  const calls: { method: string; path: string; body?: unknown }[] = []
  let pending = 0
  let role = ''

  beforeEach(() => {
    handlers.clear()
    calls.length = 0
    batches.length = 0
    onBatch.after = undefined
    onBatch.during = undefined
    stored.orchestrationEnabled = true
    role = ''
    registerOrchestrationIpc({
      getWindow: () => null,
      apiRequest: async (method, path, body) => {
        calls.push({ method, path, body })
        if (path.endsWith('/classify/pending')) {
          return {
            status: 200,
            body: {
              total: pending,
              items: Array.from({ length: pending }, (_, i) => item(i)),
              families: [{ name: 'Soap', products: 4, categories: ['Care'] }]
            }
          }
        }
        if (path.endsWith('/profile')) return { status: 200, body: { body: { roles: { classify: role } } } }
        return { status: 200, body: { applied: 1, skipped: 0 } }
      }
    })
  })

  it('switched off: no request reaches the backend or a provider', async () => {
    stored.orchestrationEnabled = false
    const res = (await handlers.get('orchestration:classify')!({}, 'pf')) as { error?: string }
    expect(res.error).toMatch(/switched off/)
    const est = (await handlers.get('orchestration:classify:estimate')!({}, 'pf')) as { error?: string }
    expect(est.error).toMatch(/switched off/)
    const advice = (await handlers.get('orchestration:suggest-mapping')!({}, 'pf', [
      { key: 'Name', examples: ['x'] }
    ])) as { error?: string }
    expect(advice.error).toMatch(/switched off/)
    expect(calls).toEqual([])
    expect(batches).toEqual([])
  })

  it('asks in batches, hands each over, and later batches see the families named so far', async () => {
    pending = 60
    role = 'profile/model'
    const res = (await handlers.get('orchestration:classify')!({}, 'pf')) as Record<string, unknown>
    expect(res).toEqual({ done: 60, total: 60, proposed: 57, unclassifiable: 3 })
    expect(batches.map((b) => b.items.length)).toEqual([25, 10, 25])
    expect(batches.every((b) => b.model === 'profile/model')).toBe(true)
    expect(batches[0].families).toEqual(['Soap'])
    expect(batches[2].families).toEqual(expect.arrayContaining(['Soap', 'Family 1']))
    const applied = calls.filter((c) => c.path.endsWith('/classify/apply'))
    expect(applied).toHaveLength(3)
    expect(applied.every((c) => c.path === '/api/v1/orchestration/portfolios/pf/classify/apply')).toBe(true)
  })

  it('reads a batch again before it goes out: what an import took away or a person decided is not sent', async () => {
    pending = 100
    onBatch.after = (n) => {
      if (n === 1) category = 'as imported meanwhile'
    }
    const res = (await handlers.get('orchestration:classify')!({}, 'pf')) as Record<string, unknown>
    category = null
    expect(res).toMatchObject({ done: 100, total: 100 })
    const late = batches.slice(3).flatMap((b) => b.items as unknown as { category: string | null }[])
    expect(late.length).toBeGreaterThan(0)
    expect(late.every((it) => it.category === 'as imported meanwhile')).toBe(true)

    batches.length = 0
    onBatch.after = () => {
      pending = 0
    }
    expect(await handlers.get('orchestration:classify')!({}, 'pf')).toMatchObject({ done: 100, total: 100 })
    expect(batches.length).toBeLessThan(4) // only those already out when the products were decided
  })

  it('products of one category are asked one batch after the other', async () => {
    pending = 60
    category = 'Care'
    let running = 0
    let most = 0
    onBatch.during = async () => {
      most = Math.max(most, ++running)
      await new Promise((resolve) => setTimeout(resolve, 1))
      running -= 1
      return true
    }
    const res = (await handlers.get('orchestration:classify')!({}, 'pf')) as Record<string, unknown>
    category = null
    expect(res).toMatchObject({ done: 60 })
    expect(most).toBe(1)
    expect(batches[1].families).toContain('Family 1')
  })

  it('without a model in the profile, the import model or the default classifies', async () => {
    pending = 3
    await handlers.get('orchestration:classify')!({}, 'pf')
    expect(batches[0].model).toBe('default/model')
    stored.matchModel = 'match/model'
    batches.length = 0
    await handlers.get('orchestration:classify')!({}, 'pf')
    expect(batches[0].model).toBe('match/model')
    stored.matchModel = ''
  })

  it('switched off mid-run: the answered batches stay, no further request goes out', async () => {
    pending = 100
    onBatch.after = (n) => {
      if (n === 2) stored.orchestrationEnabled = false
    }
    const res = (await handlers.get('orchestration:classify')!({}, 'pf')) as { done: number; error?: string }
    expect(res.error).toMatch(/switched off/)
    expect(batches).toHaveLength(2)
    expect(res.done).toBe(50)
  })

  it('switched off while a batch is out: the request is aborted, its products stay pending', async () => {
    pending = 30
    onBatch.during = (n, opts) =>
      new Promise<boolean>((resolve) => {
        if (n === 1) {
          stored.orchestrationEnabled = false
          orchestrationSwitched(false)
        }
        // A stream cut short by an abort ends without the provider's end-of-answer signal.
        if (opts.signal?.aborted) resolve(false)
        opts.signal?.addEventListener('abort', () => resolve(false))
      })
    const res = (await handlers.get('orchestration:classify')!({}, 'pf')) as { done: number; error?: string }
    expect(res.error).toMatch(/switched off/)
    expect(res.done).toBe(0)
    expect(calls.filter((c) => c.path.endsWith('/classify/apply'))).toEqual([])
  })

  it('the cost limit reaches the transport, and the run stops at it', async () => {
    pending = 100
    stored.maxCostUsd = 0.05
    const tripped: boolean[] = []
    onBatch.during = (_n, opts) => {
      opts.onCost?.('m', { cost: 0.03 } as never)
      tripped.push(Boolean(opts.budget?.aborted))
      return true
    }
    const res = (await handlers.get('orchestration:classify')!({}, 'pf')) as { done: number; error?: string }
    stored.maxCostUsd = 0
    expect(res.error).toMatch(/cost limit of \$0\.05/)
    expect(tripped).toEqual([false, true])
    expect(batches).toHaveLength(2)
    expect(res.done).toBe(50)
  })
})
