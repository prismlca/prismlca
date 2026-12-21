/**
 * One family's research end to end against a stood-in backend and research agent: it asks nothing while web search
 * is off, records the searches its end can take, reports its own total at its end, and fails an answer without its
 * list of studies instead of replacing the family's range.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Transport } from './coreCalls'

const settings: { webSearchEnabled?: boolean; researchWebLookups?: number } = {}
vi.mock('../settings', () => ({ getSettings: () => settings }))
vi.mock('../ipc/shared', () => ({ modelForActive: (m: string) => m }))

type Agent = {
  onCost: (model: string, u: { cost: number; requestId?: string }) => void
  onSearches: (s: { query: string }[]) => void
  signal?: AbortSignal
  budget?: AbortSignal
  webFetches?: number
}
const agent = vi.fn()
vi.mock('../ai/subagent', async (importOriginal) => ({
  ...(await importOriginal<typeof import('../ai/subagent')>()),
  researchModelFor: (m?: string) => m ?? 'research-default',
  runResearch: (o: Agent) => agent(o)
}))

const calls: { what: string; body?: Record<string, unknown> }[] = []
vi.mock('./referenceRecords', () => ({
  references: {
    start: async () => {
      calls.push({ what: 'start' })
      return {
        id: 'r-1',
        asked: {
          product_kind: 'Shampoo',
          sizes: ['250 ml'],
          bases: ['l'],
          indicator: 'climate change',
          unit: 'kg CO2-Eq',
          boundary: 'cradle-to-gate',
          stages: [],
          country: 'DE'
        }
      }
    },
    book: async (_api: unknown, _id: string, body: Record<string, unknown>) => {
      calls.push({ what: 'book', body })
      return { booked: true, spent_usd: null }
    },
    finish: async (_api: unknown, _id: string, body: Record<string, unknown>) => {
      calls.push({ what: 'finish', body })
      return {}
    }
  }
}))

const { researchFamily } = await import('./referenceResearch')

const research = () =>
  researchFamily({
    api: {} as Transport,
    portfolioId: 'pf-1',
    family: 'Shampoo',
    runId: null,
    model: 'm',
    capUsd: 1.5
  })

beforeEach(() => {
  settings.webSearchEnabled = true
  settings.researchWebLookups = 5
  calls.length = 0
  agent.mockReset()
})

describe('one family’s research', () => {
  it('asks nothing while web search is off in Settings', async () => {
    settings.webSearchEnabled = false
    expect(await research()).toMatchObject({ outcome: 'failed', note: 'Web search is off in Settings.' })
    expect(calls).toEqual([])
    expect(agent).not.toHaveBeenCalled()
  })

  it('records the first fifty distinct searches and reports its own total at its end', async () => {
    agent.mockImplementation(async (o: Agent) => {
      o.onSearches(Array.from({ length: 80 }, (_, i) => ({ query: `shampoo footprint ${i % 70}` })))
      o.onCost('m', { cost: 0.2, requestId: 'req-1' })
      o.onCost('m', { cost: 0.1, requestId: 'req-2' })
      return JSON.stringify({ studies: [], none: 'Nothing published for this kind of product.' })
    })
    const got = await research()
    expect(got).toMatchObject({ outcome: 'none' })
    expect(got.costUsd).toBeCloseTo(0.3)
    const end = calls.find((c) => c.what === 'finish')!.body!
    expect(end.queries).toHaveLength(50)
    expect(new Set(end.queries as string[]).size).toBe(50)
    expect(end.cost_usd).toBeCloseTo(0.3)
    expect(calls.filter((c) => c.what === 'book')).toHaveLength(2)
  })

  it('keeps an answer whose one request took it past its cap, with the searches that came after its cost', async () => {
    let cutShort: boolean | undefined
    let stopped: boolean | undefined
    agent.mockImplementation(async (o: Agent) => {
      // Anthropic's order: the request's cost first, then its searches and pages.
      o.onCost('m', { cost: 2.1, requestId: 'req-1' })
      cutShort = o.signal?.aborted ?? false
      o.onSearches([{ query: 'shampoo life cycle assessment' }])
      stopped = o.budget?.aborted
      return JSON.stringify({ studies: [], none: 'Nothing published for this kind of product.' })
    })
    expect(await research()).toMatchObject({ outcome: 'none', costUsd: 2.1 })
    expect(cutShort).toBe(false)
    expect(stopped).toBe(true)
    expect(agent.mock.calls[0][0].webFetches).toBe(3)
    expect(calls.find((c) => c.what === 'finish')!.body).toMatchObject({
      outcome: 'none',
      cost_usd: 2.1,
      queries: ['shampoo life cycle assessment']
    })
  })

  it('fails an answer without its list of studies, with what it spent', async () => {
    agent.mockImplementation(async (o: Agent) => {
      o.onCost('m', { cost: 0.4, requestId: 'req-1' })
      return JSON.stringify({ paragraph: 'Two studies of rinse-off shampoo.' })
    })
    expect(await research()).toMatchObject({ outcome: 'failed', costUsd: 0.4 })
    const end = calls.find((c) => c.what === 'finish')!.body!
    expect(end).toMatchObject({ outcome: 'failed', cost_usd: 0.4 })
    expect(String(end.note)).toContain('without its list of studies')
    // No JSON at all fails the same way.
    calls.length = 0
    agent.mockImplementation(async () => 'I could not find anything.')
    expect(await research()).toMatchObject({ outcome: 'failed' })
    expect(calls.find((c) => c.what === 'finish')!.body).toMatchObject({ outcome: 'failed', cost_usd: 0 })
  })
})
