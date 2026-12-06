import { beforeEach, describe, expect, it, vi } from 'vitest'

import { chat } from '../ai/test/fakeStream'

/**
 * The chat knows nothing of the orchestration mode: a chat turn — any turn the panel starts, with the mode
 * on or off — is offered no `orchestration` tool and reads none of the batch rules. Only a batch run's
 * unattended turn gets them, and only because the scheduler hands them in (the positive control below,
 * so this test cannot pass on a prompt that simply never changed).
 */
vi.mock('../ai/client', async () => (await import('../ai/test/fakeStream')).clientModuleMock())

const { runAgent } = await import('../ai/agent')
const { forgetTranscript } = await import('../ai/transcriptCarry')
const { batchRules, batchPolicy } = await import('./batchPolicy')
const RULES_START = batchRules({ knowledge: true, sharePrecedents: true }).slice(0, 40)
const { ORCHESTRATION_DESCRIPTION } = await import('./tool')

type Req = Parameters<typeof runAgent>[0]
type Deps = Parameters<typeof runAgent>[1]

const deps = (): Deps =>
  ({
    apiRaw: async () => ({ status: 200, body: { ok: true, databases: [] } }),
    callUiTool: async () => ({}),
    emit: () => {},
    getSkills: async () => []
  }) as unknown as Deps

const request = (over: Partial<Req> = {}): Req => ({
  chatId: 'c-1',
  model: 'z-ai/glm-5.3',
  activeDb: 'demo-model',
  history: [],
  userText: 'Build the model.',
  signal: new AbortController().signal,
  ...over
})

const offered = (): string[] =>
  ((chat.seen[0]?.tools ?? []) as Array<{ function: { name: string } }>).map((t) => t.function.name)
const system = (): string => String(chat.seen[0].messages[0].content)

beforeEach(() => {
  chat.rounds = [{ text: 'ok' }]
  chat.seen.length = 0
  forgetTranscript()
})

describe('the chat and the orchestration mode', () => {
  it('a chat turn has no orchestration tool and none of its text', async () => {
    await runAgent(request(), deps())
    expect(offered()).not.toContain('orchestration')
    expect(offered()).toContain('create_process')
    expect(system()).not.toContain(RULES_START)
    expect(system()).not.toMatch(/orchestrat|batch run/i)
    expect(JSON.stringify(chat.seen[0].tools)).not.toContain(ORCHESTRATION_DESCRIPTION.slice(0, 40))
  })

  it('a batch run’s turn gets both, from the policy the scheduler hands in', async () => {
    const policy = batchPolicy({
      api: async () => ({ status: 200, body: {} }),
      taskId: 't-1',
      attemptId: 'a-1',
      rules: { rev: 0, rules: [], skills: [] },
      family: null,
      knowledge: true,
      sharePrecedents: true
    })
    await runAgent(request({ interaction: 'unattended', policy }), deps())
    expect(offered()).toContain('orchestration')
    expect(system()).toContain(RULES_START)
  })
})
