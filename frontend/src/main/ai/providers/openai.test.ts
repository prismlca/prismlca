/**
 * The direct-OpenAI transport, checked where its differences bite: the Responses-API request body
 * (nothing OpenRouter-shaped may leave the app), the event-stream translation, the locally
 * synthesized cost (the ONLY thing the cost breaker sees on this provider), and the two error
 * semantics that differ — the quota-429 that must not be retried, and the context-400 that must
 * keep the compact-and-retry path alive.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('electron', () => ({
  app: { getPath: () => '/tmp/prism-openai-test', getAppPath: () => '/tmp/prism-openai-test' }
}))

process.env.OPENAI_API_KEY = 'test-openai-key'
process.env.OPENROUTER_API_KEY = 'test-openrouter-key'

const { streamChat, transcribeAudio } = await import('../client')
const { AiProviderError: OpenRouterError } = await import('./types')
const { setActiveProvider } = await import('./state')
const { toResponsesInput } = await import('./openai')
const { DEFAULT_OPENAI_MODEL_ID } = await import('../../../shared/aiDefaults')
import type { ChatMessage, StreamEvent } from './types'

/** One SSE response made of Responses-API events. */
function sse(events: Array<Record<string, unknown>>): Response {
  const chunk = events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join('') + 'data: [DONE]\n\n'
  return {
    ok: true,
    status: 200,
    headers: new Headers(),
    body: new ReadableStream<Uint8Array>({
      start(c) {
        c.enqueue(new TextEncoder().encode(chunk))
        c.close()
      }
    })
  } as unknown as Response
}

function fail(status: number, body: Record<string, unknown>): Response {
  return {
    ok: false,
    status,
    headers: new Headers(),
    text: async () => JSON.stringify(body),
    body: null
  } as unknown as Response
}

const completed = (usage?: Record<string, unknown>): Record<string, unknown> => ({
  type: 'response.completed',
  response: { usage }
})

async function run(
  opts: Partial<Parameters<typeof streamChat>[0]> & { model?: string }
): Promise<StreamEvent[]> {
  const events: StreamEvent[] = []
  for await (const ev of streamChat({
    model: 'gpt-6-luna',
    messages: [],
    temperature: null,
    ...opts
  })) {
    events.push(ev)
  }
  return events
}

beforeEach(() => setActiveProvider('openai'))
afterEach(() => {
  setActiveProvider('openrouter')
  vi.unstubAllGlobals()
})

describe('the request body', () => {
  it('speaks the Responses API and nothing OpenRouter-shaped', async () => {
    const fetchMock = vi.fn(async () => sse([completed()]))
    vi.stubGlobal('fetch', fetchMock)
    await run({
      messages: [
        { role: 'system', content: 'be terse' },
        { role: 'user', content: 'hi' }
      ],
      tools: [
        {
          type: 'function',
          function: { name: 'do_it', description: 'does it', parameters: { type: 'object' } }
        }
      ],
      webSearch: true,
      reasoningEffort: 'low',
      maxTokens: 30_000
    })
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('https://api.openai.com/v1/responses')
    const body = JSON.parse(init.body as string)
    // The OpenRouter request features must not travel here — this is the privacy mirror test.
    expect(body.provider).toBeUndefined()
    expect(body.usage).toBeUndefined()
    expect(body.max_tokens).toBeUndefined()
    expect((init.headers as Record<string, string>)['HTTP-Referer']).toBeUndefined()
    // …and the Responses shape does.
    expect(body.store).toBe(false)
    expect(body.stream).toBe(true)
    expect(body.max_output_tokens).toBe(30_000)
    // The system prompt opens the input as a developer message — top-level `instructions` would go after the
    // input on GPT-6.2 and later and be billed uncached on every request.
    expect(body.instructions).toBeUndefined()
    expect(body.input).toEqual([
      { role: 'developer', content: [{ type: 'input_text', text: 'be terse' }] },
      { role: 'user', content: 'hi' }
    ])
    expect(body.reasoning).toEqual({ effort: 'low' })
    // Tool specs are FLAT here, and web search is the native server tool, not openrouter:*.
    expect(body.tools).toEqual([
      { type: 'function', name: 'do_it', description: 'does it', parameters: { type: 'object' } },
      { type: 'web_search' }
    ])
    // The pages each search returned: the chat lists them and a later turn names them (searchNote.ts).
    expect(body.include).toEqual(['web_search_call.action.sources'])
  })

  it('asks for no search pages when the request has no web search', async () => {
    const fetchMock = vi.fn(async () => sse([completed()]))
    vi.stubGlobal('fetch', fetchMock)
    await run({ messages: [{ role: 'user', content: 'hi' }] })
    const body = JSON.parse((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].body as string)
    expect(body.include).toBeUndefined()
  })

  it('sends a model of the other provider nowhere — the id degrades to the OpenAI default', async () => {
    const fetchMock = vi.fn(async () => sse([completed()]))
    vi.stubGlobal('fetch', fetchMock)
    await run({ model: 'z-ai/glm-5.3' })
    const body = JSON.parse((fetchMock.mock.calls[0] as unknown as [string, RequestInit])[1].body as string)
    expect(body.model).toBe(DEFAULT_OPENAI_MODEL_ID)
  })

  it('replays tool calls and results as function_call / function_call_output items', () => {
    const messages: ChatMessage[] = [
      { role: 'system', content: 'sys' },
      { role: 'user', content: 'build it' },
      {
        role: 'assistant',
        content: 'On it.',
        tool_calls: [{ id: 'call_1', type: 'function', function: { name: 'do_it', arguments: '{"a":1}' } }]
      },
      { role: 'tool', tool_call_id: 'call_1', content: '{"ok":true}' }
    ]
    const { input } = toResponsesInput(messages)
    expect(input).toEqual([
      { role: 'developer', content: [{ type: 'input_text', text: 'sys' }] },
      { role: 'user', content: 'build it' },
      { role: 'assistant', content: 'On it.' },
      { type: 'function_call', call_id: 'call_1', name: 'do_it', arguments: '{"a":1}' },
      { type: 'function_call_output', call_id: 'call_1', output: '{"ok":true}' }
    ])
  })

  it('keeps a later system message where it stands, so the request before it stays a prefix', () => {
    const opening: ChatMessage[] = [
      { role: 'system', content: [{ type: 'text', text: 'rules' }] },
      { role: 'user', content: 'build it' },
      { role: 'assistant', content: 'Done.' }
    ]
    const before = toResponsesInput(opening).input
    const after = toResponsesInput([
      ...opening,
      { role: 'system', content: 'a note for this turn' },
      { role: 'system', content: '' },
      { role: 'user', content: 'and now?' }
    ]).input
    expect(after.slice(0, before.length)).toEqual(before)
    // An empty one is dropped, as it always was.
    expect(after.slice(before.length)).toEqual([
      { role: 'developer', content: [{ type: 'input_text', text: 'a note for this turn' }] },
      { role: 'user', content: 'and now?' }
    ])
    expect(before[0]).toEqual({ role: 'developer', content: [{ type: 'input_text', text: 'rules' }] })
  })

  it('sends {} for arguments a host cut off, and the others byte for byte', () => {
    const cut = '{"filtered_queries": '
    const kept = '{ "a": 1 }'
    const messages: ChatMessage[] = [
      { role: 'user', content: 'build it' },
      {
        role: 'assistant',
        content: null,
        tool_calls: [
          { id: 'c1', type: 'function', function: { name: 'search_background', arguments: cut } },
          { id: 'c2', type: 'function', function: { name: 'do_it', arguments: kept } }
        ]
      },
      { role: 'tool', tool_call_id: 'c1', content: '{"error":"…"}' },
      { role: 'tool', tool_call_id: 'c2', content: '{"ok":true}' }
    ]
    const { input } = toResponsesInput(messages)
    const args = (input as Array<{ type?: string; arguments?: string }>)
      .filter((i) => i.type === 'function_call')
      .map((i) => i.arguments)
    expect(args).toEqual(['{}', kept])
    // What the host delivered stays in the transcript.
    expect(messages[1].tool_calls?.[0].function.arguments).toBe(cut)
  })

  it('names a reply’s web searches ahead of its text — they do not go back as items', () => {
    const { input } = toResponsesInput([
      { role: 'user', content: 'How heavy?' },
      { role: 'assistant', content: 'About 24 kg.', web: { searches: [{ query: 'avasco Atlas weight' }] } },
      { role: 'assistant', content: 'Nothing searched.' }
    ])
    const [, searched, plain] = input as Array<{ role: string; content: string }>
    expect(searched.content).toMatch(
      /^\[Web search record kept by PrismLCA\. .*\n1\. "avasco Atlas weight" → /s
    )
    expect(searched.content).toMatch(/\]\n\nAbout 24 kg\.$/)
    expect(plain.content).toBe('Nothing searched.')
  })

  it('converts vision parts to the Responses input shapes', () => {
    const { input } = toResponsesInput([
      {
        role: 'user',
        content: [
          { type: 'text', text: 'what is on the canvas?' },
          { type: 'image_url', image_url: { url: 'data:image/png;base64,AAA' } }
        ]
      }
    ])
    expect(input).toEqual([
      {
        role: 'user',
        content: [
          { type: 'input_text', text: 'what is on the canvas?' },
          { type: 'input_image', image_url: 'data:image/png;base64,AAA' }
        ]
      }
    ])
  })
})

describe('the event stream', () => {
  it('translates text deltas, assembles tool calls, and reports who served it', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          { type: 'response.created' },
          { type: 'response.output_text.delta', delta: 'Hello' },
          {
            type: 'response.output_item.added',
            output_index: 1,
            item: { type: 'function_call', call_id: 'call_9', name: 'do_it', arguments: '' }
          },
          { type: 'response.function_call_arguments.delta', output_index: 1, delta: '{"a"' },
          { type: 'response.function_call_arguments.delta', output_index: 1, delta: ':1}' },
          {
            type: 'response.output_item.done',
            output_index: 1,
            item: { type: 'function_call', call_id: 'call_9', name: 'do_it', arguments: '{"a":1}' }
          },
          completed({ input_tokens: 10, output_tokens: 4 })
        ])
      )
    )
    const events = await run({})
    expect(events.find((e) => e.type === 'provider')).toEqual({ type: 'provider', name: 'OpenAI' })
    expect(
      events
        .filter((e) => e.type === 'delta')
        .map((e: any) => e.text)
        .join('')
    ).toBe('Hello')
    expect(events.find((e) => e.type === 'finish')).toEqual({ type: 'finish', reason: 'tool_calls' })
    const calls = events.find((e) => e.type === 'tool_calls') as any
    expect(calls.calls).toEqual([{ id: 'call_9', name: 'do_it', arguments: '{"a":1}' }])
  })

  it('drops the raw citation markers a model leaves in its text, even cut across deltas', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          { type: 'response.created' },
          { type: 'response.output_text.delta', delta: 'Washing at 40 °C. citeturn53' },
          { type: 'response.output_text.delta', delta: '9023search3 Next.' },
          { type: 'response.output_text.delta', delta: ' citeturn1' },
          { type: 'response.output_text.done' },
          completed({ input_tokens: 10, output_tokens: 4 })
        ])
      )
    )
    const events = await run({ webSearch: true })
    expect(
      events
        .filter((e) => e.type === 'delta')
        .map((e: any) => e.text)
        .join('')
    ).toBe('Washing at 40 °C.  Next. ')
  })

  it('passes a url_citation annotation on as a citations event (URL and title, no excerpt)', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          { type: 'response.created' },
          { type: 'response.output_text.delta', delta: 'Berlin has 3.7 M' },
          {
            type: 'response.output_text.annotation.added',
            annotation: {
              type: 'url_citation',
              url: 'https://destatis.de/x',
              title: 'Destatis',
              start_index: 0,
              end_index: 5
            }
          },
          {
            type: 'response.output_text.annotation.added',
            annotation: { type: 'file_citation', file_id: 'f' }
          },
          completed({ input_tokens: 10, output_tokens: 4 })
        ])
      )
    )
    const events = await run({ webSearch: true })
    expect(events.filter((e) => e.type === 'citations')).toEqual([
      { type: 'citations', citations: [{ url: 'https://destatis.de/x', title: 'Destatis' }] }
    ])
  })

  it('synthesizes the cost from the catalogue list prices and marks it as an estimate', async () => {
    // gpt-6-luna: $0.10 input / $0.01 cached / $0.50 output per 1M (models.ts).
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          completed({
            input_tokens: 1000,
            input_tokens_details: { cached_tokens: 500 },
            output_tokens: 2000
          })
        ])
      )
    )
    const events = await run({})
    const usages = events.filter((e) => e.type === 'usage') as any[]
    expect(usages).toHaveLength(1) // the engine adds no second, empty one
    const u = usages[0].usage
    // (500·0.10 + 500·0.01 + 2000·0.50) / 1e6
    expect(u.cost).toBeCloseTo(0.001055, 8)
    expect(u.estimated).toBe(true)
    expect(u.prompt_tokens).toBe(1000)
    expect(u.prompt_tokens_details.cached_tokens).toBe(500)
    expect(u.completion_tokens).toBe(2000)
    expect(u.server_tool_use).toBeUndefined() // nothing looked up: the prompt is one pass
  })

  it('prices the tokens written to the cache at the write rate, in place of the input price, by lifetime', async () => {
    // gpt-6-luna: $0.10 input / $0.01 cached per 1M; a write costs 1.25× input for 30 minutes, 2.5× for 12 hours.
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          completed({
            input_tokens: 10_000,
            input_tokens_details: {
              cached_tokens: 2_000,
              cache_write_tokens: 6_000,
              cache_write_tokens_details: { ttl_30m_tokens: 5_000, ttl_12h_tokens: 1_000 }
            },
            output_tokens: 0
          })
        ])
      )
    )
    const u = ((await run({})).find((e) => e.type === 'usage') as any).usage
    // (2,000 uncached·0.10 + 5,000·0.125 + 1,000·0.25 + 2,000 cached·0.01) / 1e6
    expect(u.cost).toBeCloseTo((200 + 625 + 250 + 20) / 1e6, 10)
    // The ledger's figures are unchanged: the whole prompt, and what was read from the cache.
    expect(u.prompt_tokens).toBe(10_000)
    expect(u.prompt_tokens_details).toEqual({ cached_tokens: 2_000 })
  })

  it('prices a write without a lifetime breakdown as the 30-minute one, the only one requested', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          completed({
            input_tokens: 10_000,
            input_tokens_details: { cached_tokens: 0, cache_write_tokens: 10_000 },
            output_tokens: 0
          })
        ])
      )
    )
    const u = ((await run({})).find((e) => e.type === 'usage') as any).usage
    expect(u.cost).toBeCloseTo((10_000 * 0.125) / 1e6, 10)
  })

  it('adds the per-call web_search fee to the synthesized cost', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          { type: 'response.output_item.added', output_index: 0, item: { type: 'web_search_call' } },
          { type: 'response.output_item.added', output_index: 1, item: { type: 'web_search_call' } },
          completed({ input_tokens: 0, output_tokens: 0 })
        ])
      )
    )
    const events = await run({ webSearch: true })
    const u = (events.find((e) => e.type === 'usage') as any).usage
    expect(u.cost).toBeCloseTo(0.02, 8) // 2 searches × $10/1k
    // No done item said what they did: counted as searches, so the counts cover every call the fee covers.
    expect(u.server_tool_use).toEqual({ web_search_requests: 2 })
  })

  it('reports the lookups with the usage by kind, which says the prompt sums several passes', async () => {
    const call = (output_index: number, action: Record<string, unknown>): Array<Record<string, unknown>> => [
      { type: 'response.output_item.added', output_index, item: { type: 'web_search_call' } },
      {
        type: 'response.output_item.done',
        output_index,
        item: { type: 'web_search_call', status: 'completed', action }
      }
    ]
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          ...call(0, { type: 'search', query: 'avasco Atlas weight' }),
          ...call(1, { type: 'open_page', url: 'https://g.ch/1' }),
          ...call(2, { type: 'find_in_page', url: 'https://g.ch/1', pattern: 'kg' }),
          ...call(3, { type: 'search', query: 'avasco Diksmuide' }),
          completed({
            input_tokens: 90_000,
            input_tokens_details: { cached_tokens: 60_000 },
            output_tokens: 10
          })
        ])
      )
    )
    const events = await run({ webSearch: true })
    const u = (events.find((e) => e.type === 'usage') as any).usage
    expect(u.server_tool_use).toEqual({
      web_search_requests: 2,
      web_fetch_requests: 1,
      find_in_page_requests: 1
    })
    // The billed sum stays the prompt figure: cost and ledger read it.
    expect(u.prompt_tokens).toBe(90_000)
    expect(u.context_tokens).toBeUndefined()
    // The page it opened is named, as a page and not as a search; finding text in it opens nothing new.
    expect(events.find((e) => e.type === 'web_fetches')).toEqual({
      type: 'web_fetches',
      fetches: [{ url: 'https://g.ch/1' }]
    })
  })

  it('names what each web search looked for, and never opening a page as a search', async () => {
    const done = (output_index: number, action: Record<string, unknown>): Record<string, unknown> => ({
      type: 'response.output_item.done',
      output_index,
      item: { type: 'web_search_call', status: 'completed', action }
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          done(0, { type: 'search', query: 'avasco Atlas weight' }),
          done(1, { type: 'search', queries: ['avasco Diksmuide', 'avasco origin'] }),
          done(2, { type: 'search', query: 'x', sources: [{ type: 'url', url: 'https://g.ch/1' }] }),
          done(3, { type: 'open_page', url: 'https://g.ch/1' }),
          completed({ input_tokens: 0, output_tokens: 0 })
        ])
      )
    )
    const events = await run({ webSearch: true })
    // The pages only where the request asked for them, which ours does not: unknown, not none.
    expect(events.find((e) => e.type === 'web_searches')).toEqual({
      type: 'web_searches',
      searches: [
        { query: 'avasco Atlas weight' },
        { query: 'avasco Diksmuide / avasco origin' },
        { query: 'x', results: [{ url: 'https://g.ch/1' }] }
      ]
    })
  })

  it('maps an exhausted-output run to finish "length"', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          { type: 'response.output_text.delta', delta: 'partial' },
          {
            type: 'response.incomplete',
            response: {
              incomplete_details: { reason: 'max_output_tokens' },
              usage: { input_tokens: 1, output_tokens: 1 }
            }
          }
        ])
      )
    )
    const events = await run({})
    expect(events.find((e) => e.type === 'finish')).toEqual({ type: 'finish', reason: 'length' })
  })
})

describe('the per-reply web-lookup ceiling', () => {
  it('caps the built-in tool calls when web search is on and a cap is set', async () => {
    const calls: Array<{ body: string }> = []
    vi.stubGlobal(
      'fetch',
      vi.fn(async (_u: string, init: RequestInit) => {
        calls.push({ body: String(init.body) })
        return sse([completed({ input_tokens: 1, output_tokens: 1 })])
      })
    )
    await run({ webSearch: true, webLookupsCap: 4 })
    await run({ webSearch: false, webLookupsCap: 4 })
    expect(JSON.parse(calls[0].body).max_tool_calls).toBe(4)
    expect(JSON.parse(calls[1].body).max_tool_calls).toBeUndefined()
  })
})

describe('a reply OpenAI never finished', () => {
  it('classifies a failure inside the stream like the refused request it stands for', async () => {
    const failing = (error: Record<string, unknown>) =>
      vi.fn(async () => sse([{ type: 'response.created' }, { type: 'response.failed', response: { error } }]))
    const run = async (): Promise<unknown> => {
      try {
        for await (const _ of streamChat({ model: 'gpt-6-luna', messages: [], temperature: null })) void _
      } catch (e) {
        return e
      }
      return null
    }
    let f = failing({ code: 'insufficient_quota', message: 'You exceeded your current quota.' })
    vi.stubGlobal('fetch', f)
    expect(await run()).toMatchObject({ code: 'credits' })
    expect(f).toHaveBeenCalledTimes(1)
    f = failing({
      code: 'context_length_exceeded',
      message: 'Your input exceeds the context window of this model.'
    })
    vi.stubGlobal('fetch', f)
    expect(await run()).toMatchObject({ code: 'context' })
    expect(f).toHaveBeenCalledTimes(1)
  })

  it('sends again a response that failed on the server before any of the reply', async () => {
    vi.useFakeTimers({ toFake: ['setTimeout'] })
    try {
      const f = vi
        .fn()
        .mockResolvedValueOnce(
          sse([
            { type: 'response.created' },
            { type: 'response.failed', response: { error: { code: 'server_error', message: 'oops' } } }
          ])
        )
        .mockResolvedValueOnce(
          sse([
            { type: 'response.created' },
            { type: 'response.output_text.delta', delta: 'Fine.' },
            { type: 'response.completed', response: { usage: { input_tokens: 10, output_tokens: 2 } } }
          ])
        )
      vi.stubGlobal('fetch', f)
      let text = ''
      const run = (async () => {
        for await (const ev of streamChat({ model: 'gpt-6-luna', messages: [], temperature: null }))
          if (ev.type === 'delta') text += ev.text
      })()
      await vi.advanceTimersByTimeAsync(5_000)
      await run
      expect(f).toHaveBeenCalledTimes(2)
      expect(text).toBe('Fine.')
    } finally {
      vi.useRealTimers()
    }
  })

  it('bills a prompt above 272K input tokens at the long-context prices, for the whole request', async () => {
    const cost = async (input: number): Promise<number | undefined> => {
      vi.stubGlobal(
        'fetch',
        vi.fn(async () =>
          sse([
            { type: 'response.created' },
            {
              type: 'response.completed',
              response: { usage: { input_tokens: input, output_tokens: 1_000_000 } }
            }
          ])
        )
      )
      for await (const ev of streamChat({ model: 'gpt-6.2-sol', messages: [], temperature: null }))
        if (ev.type === 'usage') return ev.usage.cost
      return undefined
    }
    // Sol: $2 in / $10 out up to 272K, $4 / $15 above — output included.
    expect(await cost(272_000)).toBeCloseTo(0.544 + 10, 6)
    expect(await cost(300_000)).toBeCloseTo(1.2 + 15, 6)
  })

  it('bills a cache write in a long prompt at the write rate of the long-context input price', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          {
            type: 'response.completed',
            response: {
              usage: {
                input_tokens: 300_000,
                input_tokens_details: { cached_tokens: 0, cache_write_tokens: 300_000 },
                output_tokens: 0
              }
            }
          }
        ])
      )
    )
    let cost: number | undefined
    for await (const ev of streamChat({ model: 'gpt-6.2-sol', messages: [], temperature: null }))
      if (ev.type === 'usage') cost = ev.usage.cost
    // Sol above 272K: $4 input, so a write costs $5 per 1M.
    expect(cost).toBeCloseTo(300_000 * 5e-6, 8)
  })

  it('raises instead of releasing the calls it streamed', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          { type: 'response.created' },
          // Text reached the caller first: the request is not sent again, the cut stands as an error.
          { type: 'response.output_text.delta', delta: 'Deleting.' },
          {
            type: 'response.output_item.done',
            output_index: 0,
            item: { type: 'function_call', call_id: 'c1', name: 'delete_process', arguments: '{}' }
          }
        ])
      )
    )
    const seen: StreamEvent[] = []
    await expect(
      (async () => {
        for await (const ev of streamChat({ model: 'gpt-6-luna', messages: [], temperature: null }))
          seen.push(ev)
      })()
    ).rejects.toMatchObject({ code: 'network' })
    expect(seen.some((e) => e.type === 'tool_calls')).toBe(false)
  })
})

describe('error translation', () => {
  it('treats the quota-429 as credits and does NOT retry it', async () => {
    // OpenAI sends "out of credits" as HTTP 429 (insufficient_quota). Retrying that is a
    // ten-second hang ending in the same error — one attempt, translated honestly.
    const fetchMock = vi.fn(async () =>
      fail(429, { error: { message: 'You exceeded your current quota.', type: 'insufficient_quota' } })
    )
    vi.stubGlobal('fetch', fetchMock)
    await expect(run({})).rejects.toMatchObject({ code: 'credits' })
    expect(fetchMock).toHaveBeenCalledTimes(1)
  })

  it('keeps the compact-and-retry contract: a too-long request reads as code "context"', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        fail(400, {
          error: {
            message: 'This model’s maximum context length is exceeded.',
            code: 'context_length_exceeded'
          }
        })
      )
    )
    await expect(run({})).rejects.toMatchObject({ code: 'context' })
  })

  it('speaks about OpenAI, never about OpenRouter, and stays the shared error class', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => fail(401, { error: { message: 'bad key' } }))
    )
    const err = await run({}).catch((e) => e)
    expect(err).toBeInstanceOf(OpenRouterError) // the shared AiProviderError under its alias
    expect(err.code).toBe('auth')
    expect(String(err.message)).toContain('OpenAI')
    expect(String(err.message)).not.toContain('OpenRouter')
  })
})

describe('transcription', () => {
  it('uploads multipart with a named file and books under the OpenAI STT model', async () => {
    const fetchMock = vi.fn(async () => ({
      ok: true,
      status: 200,
      json: async () => ({ text: ' hello ', usage: { type: 'duration', seconds: 120 } })
    }))
    vi.stubGlobal('fetch', fetchMock)
    const r = await transcribeAudio({
      data: Buffer.from('x').toString('base64'),
      format: 'webm',
      language: 'de'
    })
    expect(r.text).toBe('hello')
    expect(r.model).toBe('gpt-transcribe')
    expect(r.cost).toBeCloseTo(0.009, 6) // 2 min × $0.0045
    const [url, init] = fetchMock.mock.calls[0] as unknown as [string, RequestInit]
    expect(url).toBe('https://api.openai.com/v1/audio/transcriptions')
    const fd = init.body as FormData
    expect(fd).toBeInstanceOf(FormData)
    expect(fd.get('model')).toBe('gpt-transcribe')
    expect(fd.get('language')).toBe('de')
    expect((fd.get('file') as File).name).toBe('audio.webm')
    // No JSON content type — fetch writes the multipart boundary itself.
    expect((init.headers as Record<string, string>)['Content-Type']).toBeUndefined()
  })
})
