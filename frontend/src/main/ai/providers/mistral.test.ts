/**
 * The direct-Mistral transport, checked where its differences bite: the two request shapes (Chat
 * Completions, and the Conversations API for a search without tools), the thinking that arrives as content
 * parts, the two ways its models stream tool calls, the web search's lookups, the locally synthesized cost
 * (the only figure the cost breaker sees here) and the error bodies. The stream fixtures are cut from
 * replies Mistral sent on 2026-12-03.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('electron', () => ({
  app: { getPath: () => '/tmp/prism-mistral-test', getAppPath: () => '/tmp/prism-mistral-test' }
}))

process.env.MISTRAL_API_KEY = 'test-mistral-key'
process.env.OPENROUTER_API_KEY = 'test-openrouter-key'

const { streamChat, transcribeAudio } = await import('../client')
const { AiProviderError } = await import('./types')
const { setActiveProvider } = await import('./state')
const { toMistralMessages } = await import('./mistral')
const { DEFAULT_MISTRAL_MODEL_ID } = await import('../../../shared/aiDefaults')
import type { ChatMessage, StreamEvent } from './types'

/** One SSE response; Chat Completions ends with `[DONE]`, a conversation does not. */
function sse(events: Array<Record<string, unknown>>, done = true): Response {
  const chunk =
    events.map((e) => `data: ${JSON.stringify(e)}\n\n`).join('') + (done ? 'data: [DONE]\n\n' : '')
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

/** A Chat Completions chunk. */
const chunk = (
  delta: Record<string, unknown>,
  extra: Record<string, unknown> = {}
): Record<string, unknown> => ({
  id: 'x',
  object: 'chat.completion.chunk',
  model: 'mistral-large-4-0',
  choices: [{ index: 0, delta, finish_reason: null, ...((extra.choice as object) ?? {}) }],
  ...(extra.usage ? { usage: extra.usage } : {})
})
const last = (reason: string, usage: Record<string, unknown>): Record<string, unknown> =>
  chunk({ content: '' }, { choice: { finish_reason: reason }, usage })
const thinking = (text: string): Record<string, unknown> => ({
  type: 'thinking',
  thinking: [{ type: 'text', text }],
  closed: true
})

async function run(opts: Partial<Parameters<typeof streamChat>[0]> = {}): Promise<StreamEvent[]> {
  const events: StreamEvent[] = []
  for await (const ev of streamChat({ model: 'mistral-large-4-0', messages: [], temperature: null, ...opts }))
    events.push(ev)
  return events
}

/** The body the last fetch sent, parsed, with the address it went to. */
function sent(fetchMock: ReturnType<typeof vi.fn>): { url: string; body: Record<string, any> } {
  const [url, init] = fetchMock.mock.calls.at(-1) as [string, RequestInit]
  return { url, body: JSON.parse(String(init.body)) }
}

beforeEach(() => setActiveProvider('mistral'))
afterEach(() => {
  setActiveProvider('openrouter')
  vi.unstubAllGlobals()
})

describe('the Chat Completions request', () => {
  it('speaks Mistral’s Chat Completions and nothing OpenRouter-shaped', async () => {
    const f = vi.fn(async () => sse([last('stop', { prompt_tokens: 1, completion_tokens: 1 })]))
    vi.stubGlobal('fetch', f)
    await run({
      messages: [
        { role: 'system', content: 'You model LCAs.' },
        { role: 'user', content: 'hi' }
      ],
      tools: [{ type: 'function', function: { name: 'list_models', description: 'd', parameters: {} } }],
      reasoningEffort: 'low',
      sessionId: 'route-key',
      maxTokens: 40_000
    })
    const { url, body } = sent(f)
    expect(url).toBe('https://api.eu.mistral.ai/v1/chat/completions')
    expect(body).toMatchObject({
      model: 'mistral-large-4-0',
      stream: true,
      max_tokens: 40_000,
      reasoning_effort: 'low',
      tools: [{ type: 'function', function: { name: 'list_models' } }]
    })
    expect(body.messages[0]).toEqual({ role: 'system', content: 'You model LCAs.' })
    for (const k of [
      'provider',
      'session_id',
      'prompt_cache_key',
      'reasoning',
      'usage',
      'plugins',
      'temperature'
    ])
      expect(body, k).not.toHaveProperty(k)
    const [, init] = f.mock.calls.at(-1) as unknown as [string, RequestInit]
    expect((init.headers as Record<string, string>).Authorization).toBe('Bearer test-mistral-key')
  })

  it('sends a model of another provider nowhere — the id degrades to the Mistral default', async () => {
    const f = vi.fn(async () => sse([last('stop', {})]))
    vi.stubGlobal('fetch', f)
    vi.spyOn(console, 'warn').mockImplementation(() => {})
    await run({ model: 'z-ai/glm-5.3', messages: [{ role: 'user', content: 'hi' }] })
    expect(sent(f).body.model).toBe(DEFAULT_MISTRAL_MODEL_ID)
  })

  it('asks for no web search beside function tools — Chat Completions has none', async () => {
    const f = vi.fn(async () => sse([last('stop', {})]))
    vi.stubGlobal('fetch', f)
    await run({
      messages: [{ role: 'user', content: 'hi' }],
      webSearch: true,
      tools: [{ type: 'function', function: { name: 'x', description: 'd', parameters: {} } }]
    })
    const { url, body } = sent(f)
    expect(url).toMatch(/chat\/completions$/)
    expect(JSON.stringify(body)).not.toContain('web_search')
  })
})

describe('the transcript in Mistral’s shape', () => {
  it('joins the system prompts, keeps tool rounds, and sends {} for arguments a host cut off', () => {
    const messages: ChatMessage[] = [
      {
        role: 'system',
        content: [{ type: 'text', text: 'Part one.', cache_control: { type: 'ephemeral' } }]
      },
      { role: 'system', content: 'Part two.' },
      { role: 'user', content: 'Build it.' },
      {
        role: 'assistant',
        content: null,
        tool_calls: [
          { id: 'c1', type: 'function', function: { name: 'create_process', arguments: '{"name":"A"}' } },
          { id: 'c2', type: 'function', function: { name: 'create_process', arguments: '{"name":' } }
        ],
        replay: { provider: 'openrouter', model: 'x', steps: [{ any: 1 }] }
      },
      { role: 'tool', tool_call_id: 'c1', content: 'ok' },
      { role: 'tool', tool_call_id: 'c2', content: 'refused' }
    ]
    const out = toMistralMessages(messages)
    expect(out[0]).toEqual({ role: 'system', content: 'Part one.\n\nPart two.' })
    expect(out.filter((m) => m.role === 'system')).toHaveLength(1)
    expect(out[2]).toEqual({
      role: 'assistant',
      content: '',
      tool_calls: [
        { id: 'c1', type: 'function', function: { name: 'create_process', arguments: '{"name":"A"}' } },
        { id: 'c2', type: 'function', function: { name: 'create_process', arguments: '{}' } }
      ]
    })
    expect(out[3]).toEqual({ role: 'tool', tool_call_id: 'c1', content: 'ok' })
    expect(JSON.stringify(out)).not.toContain('replay')
  })

  it('sends a screenshot as an image and an attached PDF as a document_url', () => {
    const [user] = toMistralMessages([
      {
        role: 'user',
        content: [
          { type: 'text', text: 'Look.', cache_control: { type: 'ephemeral' } },
          { type: 'image_url', image_url: { url: 'data:image/png;base64,AAA' } },
          { type: 'file', file: { filename: 'a.pdf', file_data: 'data:application/pdf;base64,BBB' } }
        ]
      }
    ])
    expect(user.content).toEqual([
      { type: 'text', text: 'Look.' },
      { type: 'image_url', image_url: { url: 'data:image/png;base64,AAA' } },
      { type: 'document_url', document_url: 'data:application/pdf;base64,BBB' }
    ])
  })

  it('names a reply’s web lookups ahead of its text', () => {
    const [, assistant] = toMistralMessages([
      { role: 'user', content: 'q' },
      { role: 'assistant', content: 'Found it.', web: { searches: [{ query: 'PET density', results: [] }] } }
    ])
    expect(String(assistant.content)).toMatch(/PET density[\s\S]*Found it\.$/)
  })
})

describe('the Chat Completions stream', () => {
  it('counts the thinking, passes the text on, and says who served it', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          chunk({ role: 'assistant', content: '' }),
          chunk({ content: [thinking('The user is asking')] }),
          chunk({ content: [thinking(' for 2+3.'), { type: 'text', text: '5' }] }),
          chunk({ content: ' it is.' }),
          last('stop', { prompt_tokens: 28, completion_tokens: 48 })
        ])
      )
    )
    const events = await run({ messages: [{ role: 'user', content: '2+3?' }] })
    expect(events.find((e) => e.type === 'provider')).toEqual({ type: 'provider', name: 'Mistral' })
    const text = events.flatMap((e) => (e.type === 'delta' ? [e.text] : [])).join('')
    expect(text).toBe('5 it is.')
    const chars = events.reduce((n, e) => n + (e.type === 'reasoning' ? e.chars : 0), 0)
    expect(chars).toBe('The user is asking for 2+3.'.length)
    expect(events.find((e) => e.type === 'finish')).toEqual({ type: 'finish', reason: 'stop' })
  })

  it('assembles GLM’s streamed call and Large 4’s whole ones, two calls under one index kept apart', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          chunk({
            tool_calls: [
              {
                id: 'chatcmpl-tool-83ec',
                type: 'function',
                function: { name: 'get_density', arguments: '' },
                index: 0
              }
            ]
          }),
          chunk({ tool_calls: [{ function: { name: '', arguments: '{"material": ' }, index: 0 }] }),
          chunk({ tool_calls: [{ function: { name: '', arguments: '"PET"}' }, index: 0 }] }),
          chunk({
            tool_calls: [
              {
                id: 'ItKqwMMIP',
                type: 'function',
                function: { name: 'get_density', arguments: '{"material": "PE"}' },
                index: 1
              }
            ]
          }),
          chunk({
            tool_calls: [
              {
                id: 'Zq0aB1cD2',
                type: 'function',
                function: { name: 'list_models', arguments: '{}' },
                index: 1
              }
            ]
          }),
          last('tool_calls', { prompt_tokens: 10, completion_tokens: 5 })
        ])
      )
    )
    const events = await run({ messages: [{ role: 'user', content: 'q' }] })
    const calls = events.find((e) => e.type === 'tool_calls')
    expect(calls).toEqual({
      type: 'tool_calls',
      calls: [
        { id: 'chatcmpl-tool-83ec', name: 'get_density', arguments: '{"material": "PET"}' },
        { id: 'ItKqwMMIP', name: 'get_density', arguments: '{"material": "PE"}' },
        { id: 'Zq0aB1cD2', name: 'list_models', arguments: '{}' }
      ]
    })
    // Thinking is not sent back, so a round carries no replay.
    expect(calls).not.toHaveProperty('replay')
  })

  it('synthesizes the cost from the list prices plus the EU surcharge, cached tokens at their own price, as an estimate', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          last('stop', {
            prompt_tokens: 1000,
            completion_tokens: 100,
            prompt_tokens_details: { cached_tokens: 200 },
            completion_tokens_details: { reasoning_tokens: 60 }
          })
        ])
      )
    )
    const usage = (await run()).find((e) => e.type === 'usage')
    // Large 4: $0.70 in, $0.07 cached, $2.10 out per million, and 10 % more at the EU endpoint.
    expect(usage).toMatchObject({
      usage: {
        prompt_tokens: 1000,
        completion_tokens: 100,
        prompt_tokens_details: { cached_tokens: 200 },
        estimated: true
      }
    })
    expect(usage?.type === 'usage' && usage.usage.cost).toBeCloseTo(
      (1.1 * (800 * 0.7 + 200 * 0.07 + 100 * 2.1)) / 1e6,
      12
    )
  })

  it('reads a reply cut at the model’s own context as cut off', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => sse([last('model_length', {})]))
    )
    expect((await run()).find((e) => e.type === 'finish')).toEqual({ type: 'finish', reason: 'length' })
  })

  it('raises on a generation that failed on Mistral’s side, booking its usage and releasing no call', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse([
          chunk({ content: 'Deleting.' }),
          chunk({
            tool_calls: [
              { id: 'c1', type: 'function', function: { name: 'delete_process', arguments: '{}' }, index: 0 }
            ]
          }),
          last('error', { prompt_tokens: 1000, completion_tokens: 10 })
        ])
      )
    )
    const seen: StreamEvent[] = []
    await expect(
      (async () => {
        for await (const ev of streamChat({ model: 'mistral-large-4-0', messages: [], temperature: null }))
          seen.push(ev)
      })()
    ).rejects.toBeInstanceOf(AiProviderError)
    expect(seen.some((e) => e.type === 'tool_calls')).toBe(false)
    expect(seen.some((e) => e.type === 'finish')).toBe(false)
    const usage = seen.find((e) => e.type === 'usage')
    expect(usage?.type === 'usage' && usage.usage.cost).toBeGreaterThan(0)
  })

  it('raises instead of releasing calls from a stream that ended without its last chunk', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        sse(
          [
            chunk({ content: 'Deleting.' }),
            chunk({
              tool_calls: [
                {
                  id: 'c1',
                  type: 'function',
                  function: { name: 'delete_process', arguments: '{}' },
                  index: 0
                }
              ]
            })
          ],
          false
        )
      )
    )
    const seen: StreamEvent[] = []
    await expect(
      (async () => {
        for await (const ev of streamChat({ model: 'mistral-large-4-0', messages: [], temperature: null }))
          seen.push(ev)
      })()
    ).rejects.toBeInstanceOf(AiProviderError)
    expect(seen.some((e) => e.type === 'tool_calls')).toBe(false)
  })
})

describe('the web search (Conversations API)', () => {
  const search = (events: Array<Record<string, unknown>>): Response => sse(events, false)
  const exec = (type: string, id: string, fn: string, extra: Record<string, unknown>) => ({
    type: `tool.execution.${type}`,
    id,
    name: 'web_search',
    function: fn,
    ...extra
  })

  it('goes to the Conversations API at the global endpoint for a search without tools, storing nothing', async () => {
    const f = vi.fn(async () => search([{ type: 'conversation.response.done', usage: {} }]))
    vi.stubGlobal('fetch', f)
    await run({
      messages: [
        { role: 'system', content: 'You research.' },
        { role: 'user', content: 'PET density?' }
      ],
      webSearch: true,
      webDomains: ['plasticseurope.org'],
      reasoningEffort: 'low',
      maxTokens: 30_000
    })
    const { url, body } = sent(f)
    expect(url).toBe('https://api.mistral.ai/v1/conversations')
    expect(body).toMatchObject({
      model: 'mistral-large-4-0',
      inputs: [{ role: 'user', content: 'PET density?' }],
      tools: [{ type: 'web_search' }],
      store: false,
      stream: true,
      completion_args: { max_tokens: 30_000, reasoning_effort: 'low' }
    })
    // No domain filter exists: the allow list goes to the model as instructions.
    expect(body.instructions).toMatch(/^You research\.[\s\S]*plasticseurope\.org/)
    expect(JSON.stringify(body)).not.toContain('allowed_domains')
  })

  it('names each search and page read, cites what the text names, and prices lookups and what they read', async () => {
    const results = JSON.stringify({
      'search-result://a': { url: 'https://kg-m3.com/pet', title: 'PET density', source: 'brave' },
      'search-result://b': { url: 'https://en.wikipedia.org/wiki/PET', title: 'PET', source: 'wikipedia' }
    })
    const page = [{ type: 'text', text: JSON.stringify({ url: 'https://www.matweb.com/pet', content: '…' }) }]
    vi.stubGlobal(
      'fetch',
      vi.fn(async () =>
        search([
          { type: 'conversation.response.started', conversation_id: 'conv_1' },
          { type: 'message.output.delta', content: thinking('Search first.') },
          exec('started', 't1', 'web_search', { arguments: '{"query": "PET' }),
          exec('delta', 't1', 'web_search', { arguments: ' density"}' }),
          exec('done', 't1', 'web_search', { info: { result: results } }),
          exec('started', 't2', 'open_url', { arguments: '{"url": "https://www.matweb.com/pet"}' }),
          exec('done', 't2', 'open_url', { info: { result: page } }),
          { type: 'message.output.delta', content: 'About 1,350 kg/m³ (' },
          { type: 'message.output.delta', content: { type: 'text', text: 'https://kg-m3.com/pet).' } },
          {
            type: 'conversation.response.done',
            usage: {
              prompt_tokens: 800,
              completion_tokens: 600,
              connector_tokens: 10_000,
              connectors: { web_search: 2 }
            }
          }
        ])
      )
    )
    const events = await run({ messages: [{ role: 'user', content: 'q' }], webSearch: true })
    expect(events.flatMap((e) => (e.type === 'delta' ? [e.text] : [])).join('')).toBe(
      'About 1,350 kg/m³ (https://kg-m3.com/pet).'
    )
    expect(events.find((e) => e.type === 'web_searches')).toEqual({
      type: 'web_searches',
      searches: [
        {
          query: 'PET density',
          results: [
            { url: 'https://kg-m3.com/pet', title: 'PET density' },
            { url: 'https://en.wikipedia.org/wiki/PET', title: 'PET' }
          ]
        }
      ]
    })
    expect(events.find((e) => e.type === 'web_fetches')).toEqual({
      type: 'web_fetches',
      fetches: [{ url: 'https://www.matweb.com/pet' }]
    })
    expect(events.find((e) => e.type === 'citations')).toEqual({
      type: 'citations',
      citations: [
        { url: 'https://kg-m3.com/pet', title: 'PET density' },
        { url: 'https://en.wikipedia.org/wiki/PET', title: 'PET', uncited: true },
        { url: 'https://www.matweb.com/pet', uncited: true }
      ]
    })
    const usage = events.find((e) => e.type === 'usage')
    expect(usage).toMatchObject({
      usage: {
        prompt_tokens: 10_800,
        context_tokens: 800,
        completion_tokens: 600,
        estimated: true,
        server_tool_use: { web_search_requests: 1, web_fetch_requests: 1 }
      }
    })
    // What the search read is booked as input, at the global endpoint's list price; each billed lookup costs $0.03.
    expect(usage?.type === 'usage' && usage.usage.cost).toBeCloseTo(
      ((800 + 10_000) * 0.7 + 600 * 2.1) / 1e6 + 2 * 0.03,
      12
    )
    expect(events.find((e) => e.type === 'finish')).toEqual({ type: 'finish', reason: 'stop' })
  })

  it('raises a failed conversation like the request it stands for', async () => {
    const f = vi.fn(async () =>
      search([
        { type: 'conversation.response.started' },
        { type: 'conversation.response.error', message: 'Rate limit exceeded', code: 429 }
      ])
    )
    vi.stubGlobal('fetch', f)
    vi.useFakeTimers({ toFake: ['setTimeout'] })
    try {
      const outcome = run({
        messages: [{ role: 'user', content: 'q' }],
        webSearch: true,
        retry: { busyMs: 1 }
      }).catch((e) => e)
      await vi.advanceTimersByTimeAsync(60_000)
      expect(await outcome).toMatchObject({ code: 'rate_limit' })
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('error translation', () => {
  const refuse = (status: number, body: Record<string, unknown>) => {
    const f = vi.fn(async () => fail(status, body))
    vi.stubGlobal('fetch', f)
    return f
  }

  it('reads a bad key, a missing budget and a plan without the model, none of them retried', async () => {
    let f = refuse(401, { detail: 'Invalid API Key' })
    const auth = await run().catch((e) => e)
    expect(auth).toBeInstanceOf(AiProviderError)
    expect(auth).toMatchObject({ code: 'auth' })
    expect(String(auth.message)).toContain('Mistral')
    expect(String(auth.message)).not.toContain('OpenRouter')
    f = refuse(402, {
      message: 'No API budget configured',
      type: 'billing_no_api_budget_configured',
      code: '2314'
    })
    expect(await run().catch((e) => e)).toMatchObject({ code: 'credits' })
    expect(f).toHaveBeenCalledTimes(1)
    f = refuse(403, { message: 'Tier not allowed', type: 'tier_not_allowed', code: '1910' })
    expect(await run().catch((e) => e)).toMatchObject({ code: 'credits' })
    expect(f).toHaveBeenCalledTimes(1)
  })

  it('names the refused effort, so the agent can drop it and send the round again', async () => {
    refuse(400, {
      object: 'error',
      message:
        "reasoning_effort 'medium' is not supported for this model; supported values: ['low', 'high', 'max']",
      type: 'invalid_request_invalid_args',
      code: '3051',
      raw_status_code: 400
    })
    const err = await run({ model: 'zai-glm-5-3', reasoningEffort: 'medium' }).catch((e) => e)
    expect(err).toMatchObject({ code: 'http' })
    expect(String(err.message)).toMatch(/reasoning_effort 'medium'/)
  })

  it('points a search on a model that cannot search to the two that can', async () => {
    refuse(400, {
      object: 'Error',
      message: 'Model zai-glm-5-4 currently does not support builtin connectors.',
      type: 'invalid_request_error',
      code: 3004
    })
    const err = await run({ model: 'zai-glm-5-4', webSearch: true }).catch((e) => e)
    expect(err).toMatchObject({ code: 'http' })
    expect(String(err.message)).toMatch(/Mistral Large 4 or GLM 5\.3/)
  })

  it('keeps the compact-and-retry contract: a too-long request reads as code "context"', async () => {
    refuse(400, {
      object: 'error',
      message:
        'Prompt contains 1100000 tokens and 0 draft tokens, too large for model with 1048576 maximum context length',
      type: 'invalid_request_error'
    })
    expect(await run().catch((e) => e)).toMatchObject({ code: 'context' })
  })
})

describe('voice input', () => {
  it('is refused under Mistral without sending the recording anywhere', async () => {
    const f = vi.fn()
    vi.stubGlobal('fetch', f)
    await expect(transcribeAudio({ data: 'AAAA', format: 'webm' })).rejects.toMatchObject({ code: 'http' })
    expect(f).not.toHaveBeenCalled()
  })
})
