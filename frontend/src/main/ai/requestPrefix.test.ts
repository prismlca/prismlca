import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { StreamChatOpts } from './providers/types'
import { chat } from './test/fakeStream'

/**
 * A provider that caches on its own (no breakpoints from us) reuses a round's prompt only where the next
 * request starts with the very same bytes. So within a turn the chat loop may only ever append: a request
 * that changed anything in front — the system prompt, the tools, a message already sent — would be billed in
 * full every round, and only a provider's usage figures would show it. Compaction is the one deliberate
 * exception, and only under context pressure.
 *
 * These runs drive the real loop with scripted replies and put every request through the real transport of
 * the run's provider, recording the body exactly as it would go on the wire. Two OpenRouter models are the
 * two whose runs miss the cache once early on, in the round after the first large tool results: the body
 * proves that round is the round before it plus what the tools returned, so the miss comes from the
 * provider's side. OpenAI's default model is the third: from GPT-6.2 on, top-level `instructions` go after
 * the input and are never read from the cache, so there the system prompt has to open the input itself.
 */
const wire = vi.hoisted(() => ({ bodies: [] as string[] }))

vi.mock('./client', async () => {
  const fake = await import('./test/fakeStream')
  const { openrouterTransport } = await import('./providers/openrouter')
  const { openaiTransport } = await import('./providers/openai')
  const { getActiveProvider } = await import('./providers/state')
  return {
    // Built when the loop sends, before it appends the round's reply: what the provider would receive.
    // Toolless calls (the history summariser) are separate requests with their own prompt.
    streamChat: (opts: StreamChatOpts) => {
      const transport = getActiveProvider() === 'openai' ? openaiTransport : openrouterTransport
      if (opts.tools?.length) wire.bodies.push(transport.buildRequest(opts, 'test-key').body)
      return fake.chat.streamChat(opts)
    }
  }
})

const { runAgent } = await import('./agent')
const { forgetTranscript } = await import('./transcriptCarry')
const { runWithProvider } = await import('./providers/state')

/** A background search answer of realistic size — the kind of result after which the next round grew from
 *  about 26k to about 40k tokens in the measured runs. */
const SEARCH_ROWS = Array.from({ length: 150 }, (_, i) => ({
  id: `bg-${i}`,
  name: `market for polyester fibre, variant ${i}`,
  location: i % 2 ? 'RER' : 'GLO',
  unit: 'kg',
  reference_product: 'fibre, polyester',
  score: 0.5 + i / 1000
}))

function deps(): Parameters<typeof runAgent>[1] {
  return {
    apiRaw: async () => ({ status: 200, body: { ok: true, results: SEARCH_ROWS } }),
    callUiTool: async (name: string) => (name === 'approve_tool' ? { approved: true } : { answers: ['Yes'] }),
    emit: () => {},
    getSkills: async () => [],
    persistPlan: async () => {}
  } as unknown as Parameters<typeof runAgent>[1]
}

/** The opening of a modelling run as the logs show it: a plan, two searches side by side, a look at one
 *  hit while saying so, then the answer. */
function script(): void {
  chat.rounds = [
    {
      calls: [
        {
          id: 'p1',
          name: 'plan',
          arguments: JSON.stringify({
            title: 'T-shirt model',
            steps: [
              { step: 'Find the background datasets', status: 'in_progress' },
              { step: 'Build and calculate', status: 'pending' }
            ]
          })
        }
      ]
    },
    {
      calls: [
        { id: 's1', name: 'search_background', arguments: '{"query":"polyester fibre"}' },
        { id: 's2', name: 'search_background', arguments: '{"query":"cotton fibre"}' }
      ]
    },
    {
      text: 'Two candidates; I check the first.',
      calls: [{ id: 'd1', name: 'get_process_details', arguments: '{"uid":"bg-0"}' }]
    },
    { text: 'Done.' }
  ]
}

beforeEach(() => {
  chat.rounds = []
  chat.seen.length = 0
  wire.bodies.length = 0
  forgetTranscript()
})

describe('the request of a model without cache breakpoints only grows at its end', () => {
  // The provider, the model, and the body field that carries the conversation on its wire.
  it.each([
    ['openrouter', 'mistralai/mistral-large-4-0', 'messages'],
    ['openrouter', 'tencent/hy4', 'messages'],
    ['openai', 'gpt-6.2-sol', 'input']
  ] as const)('%s: %s', async (provider, model, field) => {
    script()
    const res = await runWithProvider(provider, () =>
      runAgent(
        {
          chatId: 'c1',
          model,
          activeDb: 'demo-model',
          history: [],
          userText: 'Model a cotton T-shirt, cradle to gate.',
          signal: new AbortController().signal
        },
        deps()
      )
    )
    expect(res.outcome).toBe('answered')
    expect(wire.bodies).toHaveLength(4)
    const bodies = wire.bodies.map(
      (b) => JSON.parse(b) as Record<string, unknown> & Record<typeof field, unknown[]>
    )
    // The scenario holds the jump the measured runs missed after: the search results at least double the
    // conversation (the tool definitions, the larger part of the body, stay as they are).
    const conversation = bodies.map((b) => JSON.stringify(b[field]))
    expect(conversation[2].length).toBeGreaterThan(conversation[1].length * 2)
    // The system prompt opens the conversation, so it is inside the prefix the next request repeats.
    const opening = JSON.stringify(bodies[0][field][0])
    expect(opening.length).toBeGreaterThan(5000)
    expect(opening).toMatch(provider === 'openai' ? /^\{"role":"developer"/ : /^\{"role":"system"/)
    for (const b of bodies) expect(b.instructions).toBeUndefined()

    for (let i = 1; i < wire.bodies.length; i++) {
      const before = bodies[i - 1]
      const after = bodies[i]
      // On the wire: the earlier body, up to the end of its last message, is where the later one starts.
      const sent = JSON.stringify(before[field])
      const end = wire.bodies[i - 1].indexOf(sent) + sent.length - 1
      expect(end).toBeGreaterThan(sent.length)
      expect(wire.bodies[i].startsWith(wire.bodies[i - 1].slice(0, end))).toBe(true)
      expect(after[field].length).toBeGreaterThan(before[field].length)
      // Everything beside the conversation — tools, routing, limits, the session key — stays as it was.
      const { [field]: _b, ...restBefore } = before
      const { [field]: _a, ...restAfter } = after
      expect(restAfter).toEqual(restBefore)
    }
  })
})
