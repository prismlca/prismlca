import { describe, expect, it, vi } from 'vitest'
import { GENERATION_URL, billedFrom, readRecords } from './generations'
import type { WebRequest } from './score'

/** A generation record's `data` in the shape OpenRouter returns for a request whose server tools ran. */
const record = (more: Record<string, unknown>): Record<string, unknown> => ({
  model: 'tencent/hy4-20261104',
  provider_name: 'Together',
  web_search_engine: 'exa',
  num_search_results: 40,
  num_fetches: 8,
  total_cost: 0.064,
  upstream_inference_cost: 0,
  tokens_prompt: 0,
  tokens_completion: 0,
  streamed: true,
  ...more
})

describe('billedFrom', () => {
  it('works the searches out of the fee on OpenRouter’s own engine', () => {
    // eight searches and eight pages: 8 × 0.007 + 8 × 0.001
    expect(billedFrom(record({}))).toEqual({ engine: 'exa', searches: 8, pages: 8, feeUsd: 0.064 })
    // fewer results than five a search: the results are no count of searches, the fee is
    expect(billedFrom(record({ num_search_results: 34, num_fetches: 7, total_cost: 0.063 })).searches).toBe(8)
    // `null` pages means none fetched
    expect(billedFrom(record({ num_search_results: 5, num_fetches: null, total_cost: 0.007 }))).toEqual({
      engine: 'exa',
      searches: 1,
      pages: 0,
      feeUsd: 0.007
    })
  })

  it('keeps the fee but claims no count where the prices are not known', () => {
    // a vendor's own search bills otherwise
    expect(billedFrom(record({ web_search_engine: 'openai', num_fetches: null, total_cost: 0.03 }))).toEqual({
      engine: 'openai',
      searches: null,
      pages: 0,
      feeUsd: 0.03
    })
    // a fee that is no whole number of searches: the prices have changed
    expect(billedFrom(record({ num_fetches: 0, total_cost: 0.0645 })).searches).toBeNull()
    // without the field the record says nothing about pages, and so nothing about searches
    const { num_fetches: _, ...noField } = record({})
    expect(billedFrom(noField)).toMatchObject({ pages: null, searches: null, feeUsd: 0.064 })
  })

  it('takes no fee from a record that books the model’s tokens, unless no tool ran', () => {
    expect(billedFrom(record({ tokens_prompt: 22218, total_cost: 0.0104 }))).toMatchObject({
      searches: null,
      feeUsd: null,
      pages: 8
    })
    expect(
      billedFrom(
        record({
          web_search_engine: null,
          num_search_results: 0,
          num_fetches: null,
          tokens_prompt: 900,
          total_cost: 0.0004
        })
      )
    ).toEqual({ engine: null, searches: 0, pages: 0, feeUsd: 0 })
  })
})

const ok = (data: unknown): Response => new Response(JSON.stringify({ data }), { status: 200 })
const status = (n: number): Response => new Response('{}', { status: n })

describe('readRecords', () => {
  it('reads the record of every request that names one, once, with the key', async () => {
    const fetchImpl = vi.fn(async (_url: string | URL | Request, _init?: RequestInit) => ok(record({})))
    const requests: WebRequest[] = [
      { search: 8, fetch: 0, asked: 11, gen: 'gen-1/a' },
      { search: 0, fetch: 0 },
      { search: 3, fetch: 0, gen: 'gen-2', billed: { engine: 'exa', searches: 3, pages: 0, feeUsd: 0.021 } }
    ]
    await readRecords(requests, 'sk-test', { fetchImpl: fetchImpl as typeof fetch })
    expect(fetchImpl).toHaveBeenCalledTimes(1)
    const [url, init] = fetchImpl.mock.calls[0]
    expect(url).toBe(`${GENERATION_URL}?id=gen-1%2Fa`)
    expect((init?.headers as Record<string, string>).Authorization).toBe('Bearer sk-test')
    expect(requests[0].billed).toEqual({ engine: 'exa', searches: 8, pages: 8, feeUsd: 0.064 })
    expect(requests[0].unread).toBeUndefined()
    expect(requests[1].billed).toBeUndefined()
    expect(requests[2].billed?.searches).toBe(3)
  })

  it('asks again for a record that is not there yet, after a pause', async () => {
    const answers = [status(404), status(503), ok(record({}))]
    const fetchImpl = vi.fn(async () => answers.shift()!)
    const wait = vi.fn(async () => {})
    const requests: WebRequest[] = [{ search: 8, fetch: 0, gen: 'gen-1' }]
    await readRecords(requests, 'k', { fetchImpl: fetchImpl as typeof fetch, wait, delayMs: 7 })
    expect(fetchImpl).toHaveBeenCalledTimes(3)
    expect(wait).toHaveBeenCalledWith(7)
    expect(requests[0].billed?.feeUsd).toBe(0.064)
  })

  it('names why a record stayed unread, and never throws', async () => {
    const wait = async (): Promise<void> => {}
    // a status no pause helps: not asked again, the next request still is
    const answers = [status(400), ok(record({}))]
    const requests: WebRequest[] = [
      { search: 1, fetch: 0, gen: 'a' },
      { search: 8, fetch: 0, gen: 'b' }
    ]
    await readRecords(requests, 'k', { fetchImpl: (async () => answers.shift()!) as typeof fetch, wait })
    expect(requests[0].unread).toBe('HTTP 400')
    expect(requests[1].billed?.searches).toBe(8)

    // the network fails on every try
    const down: WebRequest[] = [{ search: 1, fetch: 0, gen: 'a' }]
    const failing = vi.fn(async () => {
      throw new Error('getaddrinfo ENOTFOUND openrouter.ai')
    })
    await readRecords(down, 'k', { fetchImpl: failing as typeof fetch, wait, attempts: 3 })
    expect(failing).toHaveBeenCalledTimes(3)
    expect(down[0].unread).toBe('getaddrinfo ENOTFOUND openrouter.ai')

    // a reply without data
    const empty: WebRequest[] = [{ search: 1, fetch: 0, gen: 'a' }]
    await readRecords(empty, 'k', { fetchImpl: (async () => ok(null)) as typeof fetch, wait })
    expect(empty[0].unread).toBe('the record came without data')
  })

  it('stops asking once the key is turned away, and within the time the records may take', async () => {
    const fetchImpl = vi.fn(async () => status(401))
    const requests: WebRequest[] = [
      { search: 1, fetch: 0, gen: 'a' },
      { search: 2, fetch: 0, gen: 'b' }
    ]
    await readRecords(requests, 'k', { fetchImpl: fetchImpl as typeof fetch })
    expect(fetchImpl).toHaveBeenCalledTimes(1)
    expect(requests.map((r) => r.unread)).toEqual(['HTTP 401', 'HTTP 401'])

    const late = vi.fn(async () => ok(record({})))
    const timedOut: WebRequest[] = [{ search: 1, fetch: 0, gen: 'a' }]
    await readRecords(timedOut, 'k', { fetchImpl: late as typeof fetch, budgetMs: 0 })
    expect(late).not.toHaveBeenCalled()
    expect(timedOut[0].unread).toBe('out of time')
  })
})
