/**
 * A request whose stream ends without the provider's usage report — stopped, cut off by the spend ceiling,
 * failed mid-reply — is billed by the provider all the same. These tests hold that the engine books it with a
 * figure, not as a call that cost nothing: at the rate its model's reported requests ran at, else at the list
 * price, and with no figure only where neither exists.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('electron', () => ({
  app: { getPath: () => '/tmp/prism-unreported-test', getAppPath: () => '/tmp/prism-unreported-test' }
}))

process.env.OPENROUTER_API_KEY = 'test-key'

const { streamChat } = await import('../client')
const { estimateUnreported, learnFrom, resetLearnedRates } = await import('./unreportedUsage')
const { getModels } = await import('../models')
const { MISTRAL_EU_PRICE_FACTOR, priceFor, priceOn } = await import('../directModels')
const { mistralTransport } = await import('./mistral')
import type { ChatMessage, StreamChatOpts, StreamEvent } from './types'

/** A response streaming exactly this SSE text, then closing. */
function raw(text: string): Response {
  return {
    ok: true,
    status: 200,
    headers: new Headers(),
    body: new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(new TextEncoder().encode(text))
        c.close()
      }
    })
  } as unknown as Response
}

/** A finished OpenRouter reply that reports its cost. */
const reported = (cost: number, prompt: number): string =>
  'data: {"choices":[{"delta":{"content":"done"},"finish_reason":"stop"}],' +
  `"usage":{"cost":${cost},"prompt_tokens":${prompt},"completion_tokens":5}}\n\ndata: [DONE]\n\n`

/** A reply still being written when its stream ends: no finish, no usage, no `[DONE]`. */
const partial = 'data: {"choices":[{"delta":{"content":"The first half of"}}]}\n\n'

/** A prompt of `tokens` tokens at four characters a token. */
const prompt = (tokens: number): ChatMessage[] => [{ role: 'user', content: 'x'.repeat(tokens * 4) }]

/** Every event of one request, and the error it ended with; `stopAt` aborts it on the first event of that type. */
async function run(
  opts: Partial<StreamChatOpts>,
  stopAt?: StreamEvent['type']
): Promise<{ events: StreamEvent[]; error?: unknown }> {
  const stop = new AbortController()
  const events: StreamEvent[] = []
  try {
    for await (const ev of streamChat({
      model: 'm',
      messages: [],
      temperature: null,
      signal: stop.signal,
      ...opts
    })) {
      events.push(ev)
      if (ev.type === stopAt) stop.abort()
    }
  } catch (error) {
    return { events, error }
  }
  return { events }
}

const usageOf = (events: StreamEvent[]): Extract<StreamEvent, { type: 'usage' }>['usage'][] =>
  events.flatMap((e) => (e.type === 'usage' ? [e.usage] : []))

beforeEach(() => resetLearnedRates())
afterEach(() => vi.unstubAllGlobals())

describe('a request stopped before its usage report', () => {
  it('is booked at what its model’s reported requests cost per prompt token', async () => {
    // $0.02 for 1,000 prompt tokens: two cents per thousand, cache and output share included.
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(raw(reported(0.02, 1_000)))
        .mockResolvedValueOnce(raw(partial))
    )
    await run({ messages: prompt(10) })
    const { events } = await run({ messages: prompt(3_000) }, 'delta')
    const [usage] = usageOf(events)
    expect(usage.cost).toBeCloseTo(0.06, 6)
    expect(usage.estimated).toBe(true)
    // Exactly one booking, and no token counts that would read as measured in the ledger or the context meter.
    expect(usageOf(events)).toHaveLength(1)
    expect(usage.prompt_tokens).toBeUndefined()
    expect(usage.request_id).toEqual(expect.any(String))
  })

  it('is booked the same way when the stream breaks off mid-reply, before the error goes on', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(raw(reported(0.01, 1_000)))
        .mockResolvedValueOnce(raw(partial))
    )
    await run({ messages: prompt(10) })
    const { events, error } = await run({ messages: prompt(2_000) })
    expect(error).toMatchObject({ code: 'network' })
    expect(usageOf(events).map((u) => u.cost)).toEqual([expect.closeTo(0.02, 6)])
  })

  it('keeps no cost for a request that failed before a word of its reply arrived', async () => {
    // An error as the stream's first event: the provider may never have run it, and a retry would book it again.
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(raw(reported(0.01, 1_000)))
        .mockResolvedValueOnce(raw('data: {"error":{"message":"The model could not be reached."}}\n\n'))
    )
    await run({ messages: prompt(10) })
    const { events, error } = await run({ messages: prompt(2_000) })
    expect(error).toBeTruthy()
    expect(usageOf(events)).toHaveLength(1)
    expect(usageOf(events)[0].cost).toBeUndefined()
  })

  it('keeps the rates of two models apart', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(raw(reported(0.5, 1_000)))
        .mockResolvedValueOnce(raw(partial))
    )
    await run({ model: 'dear', messages: prompt(10) })
    const { events } = await run({ model: 'cheap', messages: prompt(1_000) }, 'delta')
    // `cheap` has reported nothing and OpenRouter keeps no list price here: a call without a cost, as before.
    expect(usageOf(events)).toHaveLength(1)
    expect(usageOf(events)[0].cost).toBeUndefined()
  })

  it('does not take its own estimate for a rate', async () => {
    vi.stubGlobal(
      'fetch',
      vi
        .fn()
        .mockResolvedValueOnce(raw(reported(0.01, 1_000)))
        .mockResolvedValueOnce(raw(partial))
        .mockResolvedValueOnce(raw(partial))
    )
    await run({ messages: prompt(10) })
    const first = usageOf((await run({ messages: prompt(5_000) }, 'delta')).events)[0].cost
    const second = usageOf((await run({ messages: prompt(5_000) }, 'delta')).events)[0].cost
    expect(first).toBeCloseTo(0.05, 6)
    expect(second).toBe(first)
  })
})

describe('the estimate', () => {
  /** A direct model: its prices are kept by hand (directModels.ts). */
  const direct = getModels().find((m) => m.provider === 'openai' && m.pricing)!

  it('prices a model that has not reported yet at its list price: the prompt uncached, plus what streamed', () => {
    // 1,000 tokens: below the 1,024 OpenAI caches from, so nothing is written either.
    const price = priceFor(direct, 1_000)!
    const usage = estimateUnreported('openai', { model: direct.id, messages: prompt(1_000) }, 400)
    expect(usage.cost).toBeCloseTo((1_000 * price.input + 100 * price.output) / 1e6, 9)
    expect(usage.estimated).toBe(true)
  })

  it('books a cold prompt the vendor writes into its cache at the write rate: OpenAI from 1,024 tokens', () => {
    // The first request of a conversation reads nothing from the cache and writes all of it, at 1.25× input.
    const price = priceFor(direct, 2_000)!
    const usage = estimateUnreported('openai', { model: direct.id, messages: prompt(2_000) }, 0)
    expect(usage.cost).toBeCloseTo((2_000 * price.input * 1.25) / 1e6, 9)
  })

  it('books a cold Gemini 4 prompt as written only from the day Google bills the write', () => {
    const hydrogen = getModels().find((m) => m.id === 'gemini-4-hydrogen' && m.provider === 'google')!
    const cost = (day: string, tokens: number): number | undefined => {
      vi.useFakeTimers({ toFake: ['Date'] })
      vi.setSystemTime(new Date(`${day}T12:00:00Z`))
      try {
        return estimateUnreported('google', { model: hydrogen.id, messages: prompt(tokens) }, 0).cost
      } finally {
        vi.useRealTimers()
      }
    }
    const input = priceOn(hydrogen)!.input
    expect(cost('2027-01-11', 10_000)).toBeCloseTo((10_000 * input) / 1e6, 9)
    expect(cost('2027-01-12', 10_000)).toBeCloseTo((10_000 * input * 1.25) / 1e6, 9)
    // Below the floor Gemini 4 caches from, nothing is written.
    expect(cost('2027-01-12', 4_000)).toBeCloseTo((4_000 * input) / 1e6, 9)
  })

  it('counts the tool definitions as prompt', () => {
    const tools = [
      { type: 'function' as const, function: { name: 't', description: 'd'.repeat(3_960), parameters: {} } }
    ]
    const bare = estimateUnreported('openai', { model: direct.id, messages: prompt(1_000) }, 0).cost!
    const withTools = estimateUnreported(
      'openai',
      { model: direct.id, messages: prompt(1_000), tools },
      0
    ).cost!
    expect(withTools).toBeGreaterThan(bare * 1.9)
  })

  it('learns only from a report with a cost and a prompt count', () => {
    learnFrom('openrouter', 'm', { prompt_tokens: 1_000 })
    learnFrom('openrouter', 'm', { cost: 0.4 })
    learnFrom('openrouter', 'm', { cost: Number.NaN, prompt_tokens: 1_000 })
    expect(estimateUnreported('openrouter', { model: 'm', messages: prompt(1_000) }, 0)).toEqual({})
    learnFrom('openrouter', 'm', { cost: 0.01, prompt_tokens: 1_000 })
    learnFrom('openrouter', 'm', { cost: 0.03, prompt_tokens: 1_000 })
    // The rate over every report, not the last one.
    expect(estimateUnreported('openrouter', { model: 'm', messages: prompt(1_000) }, 0).cost).toBeCloseTo(
      0.02,
      9
    )
  })

  it('adds what the endpoint adds to the list price: Mistral’s EU endpoint, not its global search', () => {
    const chat = { model: 'mistral-medium', messages: prompt(1_000), temperature: null }
    expect(mistralTransport.listPriceFactor?.(chat)).toBe(MISTRAL_EU_PRICE_FACTOR)
    expect(mistralTransport.listPriceFactor?.({ ...chat, webSearch: true })).toBe(1)
    const base = estimateUnreported('openai', { model: direct.id, messages: prompt(1_000) }, 0).cost!
    const eu = estimateUnreported('openai', { model: direct.id, messages: prompt(1_000) }, 0, 1.1).cost!
    expect(eu).toBeCloseTo(base * 1.1, 12)
  })

  it('prefers the learned rate to the list price, which knows nothing of the cache', () => {
    learnFrom('openai', direct.id, { cost: 0.001, prompt_tokens: 10_000, estimated: true })
    const usage = estimateUnreported('openai', { model: direct.id, messages: prompt(10_000) }, 4_000)
    expect(usage.cost).toBeCloseTo(0.001, 9)
  })
})
