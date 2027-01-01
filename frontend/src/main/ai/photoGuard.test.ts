/**
 * Product photos switched off while a request is still waiting: for the provider's pause, or between two attempts.
 * The switch promises that no photo goes to the AI provider from then on, so it is asked right before every attempt
 * and the request is built after the answer. With the switch left alone, every attempt sends the same bytes — a
 * provider's prompt cache depends on it.
 */
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('electron', () => ({
  app: { getPath: () => '/tmp/prism-photo-guard-test', getAppPath: () => '/tmp/prism-photo-guard-test' }
}))

for (const p of ['OPENROUTER', 'ANTHROPIC', 'OPENAI', 'GEMINI', 'MISTRAL'])
  process.env[`${p}_API_KEY`] = 'test-key'

const { streamChat } = await import('./client')
const { runAgent } = await import('./agent')
const { photoGuard, photoParts } = await import('./productPhoto')
const { providerDefaults } = await import('./roleDefaults')
const { _resetAdmissionForTests, overloaded } = await import('./providers/admission')
type ChatMessage = import('./providers/types').ChatMessage
type ProviderId = import('./providers/types').ProviderId

const PHOTO = { data_b64: '/9j/PHOTOBYTES', current: true }
const task = (): ChatMessage[] => [
  { role: 'system', content: 'You build models.' },
  { role: 'user', content: [{ type: 'text', text: 'the briefing' }, ...photoParts(PHOTO, { vision: true })] }
]

const busy = (): Response => new Response('{"error":{"message":"busy"}}', { status: 503 })
const sse = (events: unknown[]): Response =>
  new Response(events.map((e) => `data: ${typeof e === 'string' ? e : JSON.stringify(e)}\n\n`).join(''))
const answer = (): Response =>
  sse([{ choices: [{ delta: { content: 'Done.' }, finish_reason: 'stop' }] }, '[DONE]'])

/** What went over the wire, and what happens as each request arrives there. */
let bodies: string[]
let replies: Array<() => Response>
let allowed: boolean

beforeEach(() => {
  vi.useFakeTimers()
  _resetAdmissionForTests()
  bodies = []
  replies = []
  allowed = true
  vi.stubGlobal('fetch', async (_url: string, init: { body: string }) => {
    bodies.push(init.body)
    const next = replies.shift()
    if (!next) throw new Error('an unexpected request')
    return next()
  })
})
afterEach(() => {
  _resetAdmissionForTests()
  vi.unstubAllGlobals()
  vi.useRealTimers()
})

/** One request to its end, or until its second attempt went out. */
async function send(provider: ProviderId, messages: ChatMessage[]): Promise<void> {
  const stop = new AbortController()
  const run = (async () => {
    for await (const ev of streamChat({
      provider,
      model: providerDefaults(provider).chat,
      messages,
      temperature: null,
      signal: stop.signal,
      beforeSend: photoGuard(messages, () => allowed)
    }))
      if (ev.type === 'retry' && ev.phase === 'wait' && bodies.length === 2) stop.abort()
  })()
  await Promise.all([run, vi.advanceTimersByTimeAsync(120_000)])
}

const PROVIDERS: ProviderId[] = ['openrouter', 'anthropic', 'openai', 'google', 'mistral']

describe('product photos switched off while a request waits', () => {
  it.each(PROVIDERS)('sends no photo with the next attempt (%s)', async (provider) => {
    replies = [
      () => {
        allowed = false // switched off while the first attempt is out
        return busy()
      },
      busy
    ]
    await send(provider, task())
    expect(bodies).toHaveLength(2)
    expect(bodies[0]).toContain('PHOTOBYTES')
    expect(bodies[1]).not.toContain('PHOTOBYTES')
    expect(bodies[1]).toContain('Product photos were switched off')
    expect(bodies[1]).toContain('the briefing')
  })

  it.each(PROVIDERS)('sends the same bytes again while they stay on (%s)', async (provider) => {
    replies = [busy, busy]
    await send(provider, task())
    expect(bodies).toHaveLength(2)
    expect(bodies[0]).toContain('PHOTOBYTES')
    expect(bodies[1]).toBe(bodies[0])
  })

  it('sends none with a request held back by the pause another one set', async () => {
    overloaded('openrouter', 'busy', 10_000, '429')
    setTimeout(() => (allowed = false), 5_000)
    replies = [answer]
    await send('openrouter', task())
    expect(bodies).toHaveLength(1)
    expect(bodies[0]).not.toContain('PHOTOBYTES')
  })

  it('sends none when a paused reply is continued', async () => {
    replies = [
      () => {
        allowed = false
        return sse([
          { type: 'message_start', message: { usage: { input_tokens: 1, output_tokens: 1 } } },
          { type: 'content_block_start', index: 0, content_block: { type: 'text', text: 'Looking.' } },
          { type: 'content_block_stop', index: 0 },
          { type: 'message_delta', delta: { stop_reason: 'pause_turn' }, usage: { output_tokens: 1 } },
          { type: 'message_stop' }
        ])
      },
      busy
    ]
    await send('anthropic', task())
    expect(bodies).toHaveLength(2)
    expect(bodies[0]).toContain('PHOTOBYTES')
    expect(bodies[1]).toContain('Looking.')
    expect(bodies[1]).not.toContain('PHOTOBYTES')
  })

  it('lets a batch run’s turn go on without the photo', async () => {
    replies = [
      () => {
        allowed = false
        return busy()
      },
      answer
    ]
    const deps = {
      apiRaw: async () => ({ status: 200, body: { ok: true } }),
      callUiTool: async () => ({}),
      emit: () => {},
      getSkills: async () => [],
      persistPlan: async () => {}
    } as unknown as Parameters<typeof runAgent>[1]
    const run = runAgent(
      {
        chatId: 'photo-guard',
        model: providerDefaults('openrouter').chat,
        activeDb: 'demo-model',
        history: [],
        userText: 'the briefing',
        photo: PHOTO,
        photosAllowed: () => allowed,
        signal: new AbortController().signal
      },
      deps
    )
    await vi.advanceTimersByTimeAsync(120_000)
    expect((await run).outcome).toBe('answered')
    expect(bodies).toHaveLength(2)
    expect(bodies[0]).toContain('PHOTOBYTES')
    expect(bodies[1]).not.toContain('PHOTOBYTES')
  })
})
