import { beforeEach, describe, expect, it, vi } from 'vitest'
import { chat } from './test/fakeStream'
import type { ModelStanding, StandingTarget } from './tools/context'

/**
 * The chat learns before each turn that a change would mark its model outdated (an accepted model of the
 * orchestration mode): in a user-role message in front of the person's own, never in the system prompt, whose
 * change would cost the whole cached prefix the moment the model goes outdated. A standing nothing is at stake in
 * (already outdated) is not repeated there.
 */
vi.mock('./client', async () => (await import('./test/fakeStream')).clientModuleMock())

const { runAgent } = await import('./agent')
const { forgetTranscript } = await import('./transcriptCarry')

const NOTE =
  'A batch run of the orchestration mode built this model, and it is accepted in portfolio “Drugstore”.'

function deps(standing: ModelStanding | null): {
  asked: StandingTarget[]
  deps: Parameters<typeof runAgent>[1]
} {
  const asked: StandingTarget[] = []
  return {
    asked,
    deps: {
      apiRaw: async () => ({ status: 200, body: { ok: true } }),
      callUiTool: async () => ({}),
      emit: () => undefined,
      getSkills: async () => [],
      modelStanding: async (_apiRaw, target) => {
        asked.push(target)
        return standing
      }
    }
  }
}

const request = (): Parameters<typeof runAgent>[0] => ({
  chatId: 'c-standing',
  model: 'z-ai/glm-5.3',
  activeDb: 'Shampoo',
  history: [],
  userText: 'Set the electricity of the filling line to 0.07 kWh.',
  signal: new AbortController().signal
})

beforeEach(() => {
  chat.rounds = [{ text: 'Done.' }]
  chat.seen.length = 0
  forgetTranscript()
})

describe('the chat hears where its model stands before the turn', () => {
  it('says it in front of the person’s message, and keeps it out of the system prompt', async () => {
    const d = deps({ atStake: true, note: NOTE, database: 'Shampoo' })
    await runAgent(request(), d.deps)
    expect(d.asked).toEqual(['Shampoo'])
    const sent = chat.seen[0].messages
    expect(sent.map((m) => m.role)).toEqual(['system', 'user', 'user'])
    expect(String(sent[1].content)).toBe(NOTE)
    expect(String(sent[2].content)).toContain('Set the electricity of the filling line')
    expect(String(sent[0].content)).not.toContain('Drugstore')
  })

  it('the next turn carries the last one as it was and is told again, in front of its own message', async () => {
    const d = deps({ atStake: true, note: NOTE, database: 'Shampoo' })
    await runAgent(request(), d.deps)
    chat.rounds = [{ text: 'Yes.' }]
    await runAgent(
      {
        ...request(),
        history: [
          { role: 'user', content: request().userText },
          { role: 'assistant', content: 'Done.' }
        ],
        userText: 'Is it saved?'
      },
      d.deps
    )
    const sent = chat.seen[1].messages
    // Carried, not rebuilt from prose: the first turn's note is still where it was.
    expect(sent.map((m) => m.role)).toEqual(['system', 'user', 'user', 'assistant', 'user', 'user'])
    expect(String(sent[1].content)).toBe(NOTE)
    expect(String(sent[4].content)).toBe(NOTE)
    expect(String(sent[5].content)).toContain('Is it saved?')
  })

  it('an outdated model, or one no run built, adds nothing before the turn', async () => {
    for (const standing of [{ atStake: false, note: NOTE, database: 'Shampoo' }, null]) {
      chat.rounds = [{ text: 'Done.' }]
      chat.seen.length = 0
      forgetTranscript()
      await runAgent(request(), deps(standing).deps)
      const sent = chat.seen[0].messages
      expect(sent.map((m) => m.role)).toEqual(['system', 'user'])
      expect(sent.some((m) => String(m.content).includes('Drugstore'))).toBe(false)
    }
  })
})
