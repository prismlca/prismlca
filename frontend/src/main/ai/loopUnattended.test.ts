import { beforeEach, describe, expect, it } from 'vitest'
import { vi } from 'vitest'
import { chat, FakeOpenRouterError } from './test/fakeStream'
import type { Tool } from './tools'

/**
 * An unattended run (unattended.ts) and a tool that ends a run: what the model is offered, what it is
 * refused, and that a terminal result ends the run even when the same reply holds more calls. Offline,
 * on the scripted stream (test/fakeStream.ts), like loop.test.ts.
 */
vi.mock('./client', async () => (await import('./test/fakeStream')).clientModuleMock())

const { runAgent } = await import('./agent')
const { forgetTranscript } = await import('./transcriptCarry')
const { UNATTENDED_IRREVERSIBLE } = await import('./unattended')

type Req = Parameters<typeof runAgent>[0]
type Deps = Parameters<typeof runAgent>[1]

const ui: string[] = []
const backend: Array<{ method: string; path: string; headers?: Record<string, string> }> = []

const deps = (): Deps =>
  ({
    apiRaw: async (method: string, path: string, _body?: unknown, headers?: Record<string, string>) => {
      backend.push({ method, path, headers })
      return { status: 200, body: { ok: true, databases: [] } }
    },
    callUiTool: async (name: string) => {
      ui.push(name)
      return { approved: true }
    },
    emit: () => {},
    getSkills: async () => [{ name: 'Live skill', description: 'from the store', content: 'live' }]
  }) as Deps

let finished = 0
const ending: Tool = {
  spec: {
    type: 'function',
    function: {
      name: 'end_work',
      description: 'End the work.',
      parameters: { type: 'object', properties: { action: { type: 'string' }, note: { type: 'string' } } }
    }
  },
  effectOf: () => 'write',
  run: async () => {
    finished++
    return { result: JSON.stringify({ ok: true }), terminal: true }
  }
}

const request = (over: Partial<Req> = {}): Req => ({
  chatId: 'c-unattended',
  model: 'z-ai/glm-5.3',
  activeDb: 'demo-model',
  history: [],
  userText: 'Build the model.',
  interaction: 'unattended',
  policy: { rules: '- **Unattended run.** RULES-OF-THE-CALLER', tools: { end_work: ending } },
  signal: new AbortController().signal,
  ...over
})

const offered = (i = 0): string[] =>
  ((chat.seen[i]?.tools ?? []) as Array<{ function: { name: string } }>).map((t) => t.function.name)

beforeEach(() => {
  chat.rounds = []
  chat.seen.length = 0
  ui.length = 0
  backend.length = 0
  finished = 0
  forgetTranscript()
})

describe('runAgent — unattended', () => {
  it('offers no question, canvas or undo tool, and the caller’s tool and rules instead', async () => {
    chat.rounds = [{ text: 'Done.' }]
    await runAgent(request(), deps())
    const names = offered()
    for (const off of ['ask_user', 'set_chat_title', 'canvas_view', 'screenshot_canvas', 'history'])
      expect(names).not.toContain(off)
    expect(names).toContain('end_work')
    expect(names).toContain('create_process')
    const system = String(chat.seen[0].messages[0].content)
    expect(system).toContain('RULES-OF-THE-CALLER')
    expect(system).not.toMatch(/ask_user|confirmation card/)
    // The first turn of a new chat is not told to title it: nobody offered the tool.
    expect(JSON.stringify(chat.seen[0].messages.at(-1))).not.toContain('set_chat_title')
  })

  it('refuses a question and an irreversible action instead of asking anyone', async () => {
    chat.rounds = [
      {
        calls: [
          { id: 'a', name: 'ask_user', arguments: '{"question":"Which one?","options":[{"label":"A"}]}' },
          { id: 'b', name: 'manage_method_family', arguments: '{"action":"delete","family":"Mine"}' }
        ]
      },
      { text: 'I left both out.' }
    ]
    const res = await runAgent(request(), deps())
    expect(ui).toEqual([])
    const results = chat.seen[1].messages.filter((m) => m.role === 'tool').map((m) => String(m.content))
    expect(results[0]).toMatch(/switched off/)
    expect(results[1]).toContain(UNATTENDED_IRREVERSIBLE.slice(0, 40))
    expect(backend.some((b) => b.method === 'DELETE' || b.path.includes('delete'))).toBe(false)
    expect(res.outcome).toBe('answered')
  })

  it('ends the run at a terminal result and runs nothing after it in the same reply', async () => {
    chat.rounds = [
      {
        calls: [
          { id: 'a', name: 'list_models', arguments: '{}' },
          { id: 'b', name: 'end_work', arguments: '{"action":"finish","note":"done"}' },
          { id: 'c', name: 'create_process', arguments: '{"name":"late","unit":"kg"}' },
          { id: 'd', name: 'end_work', arguments: '{"action":"finish","note":"again"}' }
        ]
      },
      { text: 'should never be asked for' }
    ]
    const res = await runAgent(request(), deps())
    expect(chat.seen).toHaveLength(1)
    expect(finished).toBe(1)
    expect(res.outcome).toBe('answered')
    expect(res.endedBy).toBe('end_work')
    expect(backend.some((b) => b.method === 'POST' && b.path.includes('activities'))).toBe(false)
    expect(res.trace.map((t) => t.name)).toEqual(['list_models', 'end_work'])
  })

  it('uses the caller’s turn id, and a frozen skill list instead of the store', async () => {
    chat.rounds = [
      { calls: [{ id: 'a', name: 'get_skill', arguments: '{"name":"Frozen"}' }] },
      { text: 'ok' }
    ]
    const res = await runAgent(
      request({
        turnId: 'op1234567890abcdefghij',
        skills: [{ name: 'Frozen', description: 'frozen at the start', content: 'FROZEN-TEXT' }]
      }),
      deps()
    )
    expect(res.turnId).toBe('op1234567890abcdefghij')
    const system = String(chat.seen[0].messages[0].content)
    expect(system).toContain('Frozen')
    expect(system).not.toContain('Live skill')
    expect(backend.some((b) => b.path.startsWith('/api/v1/ai/skills'))).toBe(false)
    const tool = chat.seen[1].messages.find((m) => m.role === 'tool')
    expect(String(tool?.content)).toContain('FROZEN-TEXT')
  })

  it('refuses a caller’s turn id the backend would not take, instead of running under another', async () => {
    chat.rounds = [{ text: 'ok' }]
    await expect(runAgent(request({ turnId: 'not a turn id!' }), deps())).rejects.toThrow(/turn id/)
    await expect(runAgent(request({ turnId: 'a'.repeat(61) }), deps())).rejects.toThrow(/turn id/)
    expect(chat.seen).toHaveLength(0)
  })

  it('counts a slot tool without its own effect declaration as irreversible, and refuses it', async () => {
    const bare: Tool = {
      spec: { ...ending.spec, function: { ...ending.spec.function, name: 'bare' } },
      run: ending.run
    }
    chat.rounds = [{ calls: [{ id: 'a', name: 'bare', arguments: '{}' }] }, { text: 'left out' }]
    await runAgent(request({ policy: { rules: '- x', tools: { bare } } }), deps())
    expect(finished).toBe(0)
    const result = chat.seen[1].messages.find((m) => m.role === 'tool')
    expect(String(result?.content)).toContain(UNATTENDED_IRREVERSIBLE.slice(0, 40))
  })

  it('tells a caller’s tool the round of each call, and every round whose answers an overflow rescue dropped', async () => {
    const seen: Array<{ round?: number; unread?: number[] }> = []
    const note: Tool = {
      spec: { ...ending.spec, function: { ...ending.spec.function, name: 'note' } },
      effectOf: () => 'read',
      run: async (_args, ctx) => {
        seen.push({ round: ctx.round, unread: ctx.unreadRounds && [...ctx.unreadRounds] })
        return 'z'.repeat(6000)
      }
    }
    const overflow = {
      throws: new FakeOpenRouterError("Request too long for this model's context window.", 'context')
    }
    chat.rounds = [
      {
        calls: [
          { id: 'a', name: 'note', arguments: '{"note":"1"}' },
          { id: 'b', name: 'note', arguments: '{"note":"2"}' }
        ]
      },
      overflow,
      { calls: [{ id: 'c', name: 'note', arguments: '{"note":"3"}' }] },
      overflow,
      { calls: [{ id: 'd', name: 'note', arguments: '{"note":"4"}' }] },
      { text: 'done' }
    ]
    chat.toolless = () => ({ text: '- notes' }) // the summary of the dropped answers, out of band
    await runAgent(request({ policy: { rules: '- x', tools: { note } } }), deps()).finally(() => {
      chat.toolless = undefined
    })
    // Both calls of one reply share its round. Each rescue dropped the last round's answers before the model read
    // them, and the list keeps them all: a tool that is called only later still learns of both.
    expect(seen).toEqual([
      { round: 0 },
      { round: 0 },
      { round: 1, unread: [0] },
      { round: 2, unread: [0, 1] }
    ])
  })

  it('leaves the chat as it was: no slot tool without the unattended interaction', async () => {
    chat.rounds = [{ text: 'ok' }]
    await runAgent(request({ interaction: undefined }), deps())
    expect(offered()).not.toContain('end_work')
    expect(offered()).toContain('ask_user')
    expect(String(chat.seen[0].messages[0].content)).not.toContain('RULES-OF-THE-CALLER')
  })
})
