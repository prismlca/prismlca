import { describe, expect, it, vi } from 'vitest'

import type { ToolCtx } from '../ai/tools'
import { fakeBackend, Refusal } from './test/fakeBackend'
import { orchestrationTool } from './tool'

/** A worker reports a delivered value it takes for wrong: recorded, already judged, or for a field nobody delivered. */
describe('the doubt_data action', () => {
  const ctx = { activeDb: 'Shampoo', api: vi.fn() } as unknown as ToolCtx
  const call = { action: 'doubt_data', field: 'volume', likely: '750 ml', reason: 'Gross weight 0.81 kg.' }
  const run = (answer: (body: unknown) => unknown, args: Record<string, unknown> = call) => {
    const { api, seen } = fakeBackend({ 'POST /api/v1/orchestration/attempts/a-1/doubts': answer })
    const tool = orchestrationTool({
      api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules: { rev: 1, rules: [], skills: [] },
      family: 'Shampoo',
      knowledge: true,
      sharePrecedents: true
    })
    return { out: tool.run(args, ctx), seen }
  }
  const doubt = {
    id: 'V-1',
    field: 'volume',
    delivered: '1 l',
    likely: '750 ml',
    state: 'suspected',
    right_value: ''
  }

  it('records it, and says the value still has to be settled for the model', async () => {
    const { out, seen } = run(() => doubt)
    expect(await out).toMatch(/^Recorded: volume, delivered as 1 l, is in doubt\..*assume.*need_decision/)
    expect(seen[0].body).toEqual({ field: 'volume', likely: '750 ml', reason: 'Gross weight 0.81 kg.' })
  })

  it('answers with a person’s judgement where there is one', async () => {
    expect(await run(() => ({ ...doubt, state: 'wrong', right_value: '700 ml' })).out).toContain(
      'the right value is 700 ml: use that'
    )
    expect(await run(() => ({ ...doubt, state: 'right' })).out).toContain('right as delivered (1 l): use it')
  })

  it('passes on which fields there are, and asks for what is missing', async () => {
    const refuse = (): never => {
      throw new Refusal(400, 'This product has no field “size”. It has: name, volume.', 'doubt_invalid')
    }
    expect(await run(refuse, { ...call, field: 'size' }).out).toContain('It has: name, volume.')
    const { out, seen } = run(() => doubt, { ...call, likely: ' ' })
    expect(await out).toContain('needs field')
    expect(seen).toEqual([])
  })
})
