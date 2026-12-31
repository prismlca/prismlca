import { describe, expect, it, vi } from 'vitest'

import type { ToolCtx } from '../ai/tools'
import { fakeBackend } from './test/fakeBackend'
import { orchestrationTool } from './tool'

/**
 * What the knowledge base's write actions answer the worker: what the call did, and to whom — so that a
 * correction's list of other models does not read as work, and apply is not taken for a change of the model.
 */

const ctx = { activeDb: 'Shampoo', api: vi.fn() } as unknown as ToolCtx
const R = '/api/v1/orchestration/attempts/a-1/knowledge'

const toolWith = (routes: Parameters<typeof fakeBackend>[0]) =>
  orchestrationTool({
    api: fakeBackend(routes).api,
    taskId: 't-1',
    attemptId: 'a-1',
    rules: { rev: 1, rules: [], skills: [] },
    family: 'shampoo',
    knowledge: true,
    sharePrecedents: true
  })

const entry = { id: 'K-0008', version: 2, topic: 'Recipe shares', statement: 'SLES 9 %.', scope: {} }

describe('a correction of a knowledge entry', () => {
  it('names the other models by name and state, and says they need nothing from the worker', async () => {
    const tool = toolWith({
      [`POST ${R}/K-0008/replace`]: () => ({
        entry,
        affected: [
          {
            version: 1,
            inherited: 0,
            binding_id: 'b-2',
            database: 'Soap, refill',
            state: 'stale',
            product_name: 'Soap, refill',
            product_id: 'p-2',
            chat_id: 'c-2'
          },
          { version: 1, binding_id: 'b-3', database: 'Soap, lavender', state: 'incomplete' }
        ]
      })
    })
    const out = JSON.parse(
      String(await tool.run({ action: 'knowledge_replace', id: 'K-0008', version: 1, reason: 'r' }, ctx))
    )
    expect(out.entry).toEqual(entry)
    // The run's ids say nothing the worker can act on.
    expect(out.affected).toEqual([
      { model: 'Soap, refill', state: 'stale' },
      { model: 'Soap, lavender', state: 'incomplete' }
    ])
    // The record moved, the model did not: the worker still owes its own model the correction.
    expect(out.note).toMatch(
      /^Your model is on record as using K-0008 v2; nothing in the model itself changed/
    )
    expect(out.note).toContain('nothing for you to do about them')
    expect(out.note).toContain('A "stale" one had been published or accepted')
  })

  it('sends what shows the entry wrong beyond the work order apart from the entry', async () => {
    const sent: unknown[] = []
    const tool = toolWith({
      [`POST ${R}/K-0008/replace`]: (body: unknown) => (sent.push(body), { entry, affected: [] })
    })
    const call = { action: 'knowledge_replace', id: 'K-0008', version: 1, reason: 'r', statement: 'PET.' }
    await tool.run({ ...call, beyond_order: 'The producer says so of the range.' }, ctx)
    await tool.run(call, ctx)
    expect(sent).toMatchObject([
      { entry: { statement: 'PET.' }, reason: 'r', beyond_order: 'The producer says so of the range.' },
      { entry: { statement: 'PET.' }, reason: 'r', beyond_order: '' }
    ])
  })

  it('says so when no other model used it, and passes a refusal on as it came', async () => {
    const tool = toolWith({ [`POST ${R}/K-0008/replace`]: () => ({ entry, affected: [] }) })
    const out = JSON.parse(
      String(await tool.run({ action: 'knowledge_replace', id: 'K-0008', version: 1, reason: 'r' }, ctx))
    )
    expect(out).toEqual({
      entry,
      note:
        'Your model is on record as using K-0008 v2; nothing in the model itself changed: make what the ' +
        'correction changes there yourself, if you have not yet. No other model used an earlier version.'
    })

    const refused = { refused: 'K-0008 is at v3 now, not v1.', code: 'knowledge_moved_on', entries: [entry] }
    const moved = toolWith({ [`POST ${R}/K-0008/replace`]: () => refused })
    expect(
      JSON.parse(
        String(await moved.run({ action: 'knowledge_replace', id: 'K-0008', version: 1, reason: 'r' }, ctx))
      )
    ).toEqual(refused)
  })
})

describe('apply', () => {
  it('says what it recorded, and that the model itself is not changed', async () => {
    const tool = toolWith({ [`POST ${R}/K-0007/apply`]: () => ({ applied: { id: 'K-0007', version: 1 } }) })
    const out = JSON.parse(String(await tool.run({ action: 'apply', id: 'K-0007', version: 1 }, ctx)))
    expect(out.applied).toEqual({ id: 'K-0007', version: 1 })
    expect(out.note).toMatch(/^Recorded: your model uses K-0007 v1, and a later correction/)
    expect(out.note).toContain('it changes nothing in the model')
  })

  it('passes a refusal on as it came', async () => {
    const refused = {
      refused: 'This product has no model yet to apply an entry to.',
      code: 'no_model',
      entries: []
    }
    const tool = toolWith({ [`POST ${R}/K-0007/apply`]: () => refused })
    expect(JSON.parse(String(await tool.run({ action: 'apply', id: 'K-0007', version: 1 }, ctx)))).toEqual(
      refused
    )
  })
})
