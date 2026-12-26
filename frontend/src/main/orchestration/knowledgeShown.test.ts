import { describe, expect, it, vi } from 'vitest'

import { RESULT_BASE_CHARS, capToolResult } from '../ai/resultBudget'
import type { ToolCtx } from '../ai/tools'
import { KnowledgeShown, answerRoom } from './knowledgeShown'
import type { Briefing } from './runRecords'
import { fakeBackend } from './test/fakeBackend'
import { orchestrationTool } from './tool'

/**
 * What an attempt has read of the knowledge base, and the list its writes send: the briefing's entries, then the
 * whole entries an answer of the tool brought, from the model's next reply on. The backend's refusal for unread
 * entries is test_orchestration_knowledge.py's; here only what the main process counts and sends.
 */

const rules: Briefing['rules'] = { rev: 1, rules: [], skills: [] }
const entry = (id: string, version = 1) => ({ id, version, topic: `Topic ${id}`, statement: 's', scope: {} })
const at = (round?: number) => ({ activeDb: 'Shampoo', api: vi.fn(), round }) as unknown as ToolCtx
const WRITE = '/api/v1/orchestration/attempts/a-1/knowledge'
const write = { action: 'knowledge_write', topic: 'Cap mass', statement: '3 g.', basis: 'b', estimated: true }

function tool(routes: Parameters<typeof fakeBackend>[0], briefed: Briefing['knowledge'] = []) {
  const { api, seen } = fakeBackend(routes)
  const t = orchestrationTool({
    api,
    taskId: 't-1',
    attemptId: 'a-1',
    rules,
    family: 'shampoo',
    knowledge: true,
    sharePrecedents: true,
    shown: new KnowledgeShown(briefed)
  })
  const sent = (path = WRITE) =>
    seen.filter((s) => s.path === path).map((s) => (s.body as { shown: unknown }).shown)
  return { t, sent }
}

describe('what an attempt has read of the knowledge base', () => {
  it('counts an answer’s whole entries from the next round on, at the version read by then', () => {
    const shown = new KnowledgeShown([entry('K-0001')])
    shown.heard(JSON.stringify({ entries: [entry('K-0002'), entry('K-0001', 2)] }), 3)
    expect(shown.read(3)).toEqual([{ id: 'K-0001', version: 1 }])
    expect(shown.read(4)).toEqual([
      { id: 'K-0001', version: 2 },
      { id: 'K-0002', version: 1 }
    ])
    // A mention without the statement is not a reading: a topic, an applied id, a precedent's list.
    shown.heard(JSON.stringify({ entries: [{ id: 'K-0003', version: 1, topic: 'Pallet' }] }), 4)
    shown.heard(JSON.stringify({ applied: { id: 'K-0004', version: 1 }, entry: { id: 'K-0005' } }), 4)
    shown.heard(JSON.stringify({ knowledge: [entry('K-0006')] }), 4)
    // An answer that may be cut on its way to the model counts for nothing; neither does a sentence.
    shown.heard(JSON.stringify({ entries: [entry('K-0007')], pad: 'x'.repeat(RESULT_BASE_CHARS) }), 4)
    shown.heard('Recorded as D-1.', 4)
    expect(shown.read(9).map((e) => e.id)).toEqual(['K-0001', 'K-0002'])
  })

  it('counts an answer as far as the conversation’s budget lets it through whole', () => {
    // 40 entries of about 1 500 characters: more than an ordinary answer, whole for a model with a known budget.
    const many = Array.from({ length: 40 }, (_, k) => ({
      ...entry(`K-${String(k + 1).padStart(4, '0')}`),
      statement: 'x'.repeat(1_450)
    }))
    const answer = JSON.stringify({ refused: 'Not saved: …', code: 'knowledge_unread', entries: many })
    const read = (chars?: number) => {
      const shown = new KnowledgeShown()
      shown.heard(answer, 1, chars)
      // What counts as read is what the loop passes on uncut.
      if (chars) expect(shown.read(2).length > 0).toBe(!capToolResult(answer, undefined, chars).truncated)
      return shown.read(2).length
    }
    expect(read(400_000)).toBe(40)
    expect(read(200_000)).toBe(0)
    expect(read()).toBe(0)
    // The room a write asks for stays below what such an answer may hold.
    expect(answerRoom(400_000)).toBe(76_000)
    expect(answerRoom(10_000_000)).toBe(116_000)
    expect(answerRoom(undefined)).toBe(26_000)
  })

  it('counts nothing of a round whose answers the loop dropped before the model read them', () => {
    const shown = new KnowledgeShown()
    shown.heard(JSON.stringify({ entries: [entry('K-0001')] }), 2)
    shown.dropped([2])
    expect(shown.read(3)).toEqual([])
    // Shown again in a later answer, it counts from then on.
    shown.heard(JSON.stringify({ entries: [entry('K-0001')] }), 3)
    expect(shown.read(4)).toEqual([{ id: 'K-0001', version: 1 }])
  })

  it('outside the chat’s loop, without a round, counts each call as its own round', () => {
    const shown = new KnowledgeShown()
    shown.heard(JSON.stringify({ entry: entry('K-0001') }), undefined)
    expect(shown.read(undefined)).toEqual([{ id: 'K-0001', version: 1 }])
  })
})

describe('the list a worker’s write sends', () => {
  it('holds back what the same reply’s search or refusal brought until the model has read it', async () => {
    let n = 0
    const { t, sent } = tool(
      {
        'GET /api/v1/orchestration/tasks/t-1/knowledge': () => ({ entries: [entry('K-0002')] }),
        [`POST ${WRITE}`]: () =>
          n++ === 0
            ? { refused: 'Not saved: K-0003 …', code: 'knowledge_unread', entries: [entry('K-0003', 2)] }
            : { entry: entry(`K-000${n + 3}`) }
      },
      [entry('K-0001')]
    )
    // One reply: a search, then two writes. Neither write has read the search's answer, and the second has not
    // read the first one's refusal either.
    await t.run({ action: 'knowledge_search', query: 'cap' }, at(2))
    expect(JSON.parse(String(await t.run(write, at(2))))).toMatchObject({ code: 'knowledge_unread' })
    await t.run({ ...write, topic: 'Cap colour' }, at(2))
    // The next reply has read both answers.
    await t.run({ ...write, topic: 'Label' }, at(3))
    const [first, second, third] = sent()
    expect(first).toEqual([{ id: 'K-0001', version: 1 }])
    expect(second).toEqual(first)
    expect(third).toEqual([
      { id: 'K-0001', version: 1 },
      { id: 'K-0002', version: 1 },
      { id: 'K-0003', version: 2 },
      { id: 'K-0005', version: 1 }
    ])
  })

  it('counts a settled claim and a correction, sends the list with a correction, and not an applied id', async () => {
    const { t, sent } = tool({
      'POST /api/v1/orchestration/attempts/a-1/knowledge/K-0001/replace': () => ({
        entry: entry('K-0001', 3),
        affected: []
      }),
      'POST /api/v1/orchestration/attempts/a-1/knowledge/K-0002/apply': () => ({
        applied: { id: 'K-0002', version: 1 }
      }),
      'POST /api/v1/orchestration/attempts/a-1/claims': () => ({ state: 'settled', entry: entry('K-0005') }),
      [`POST ${WRITE}`]: () => ({ entry: entry('K-0006') })
    })
    await t.run({ action: 'knowledge_replace', id: 'K-0001', version: 2, reason: 'r', statement: 'x' }, at(1))
    await t.run({ action: 'apply', id: 'K-0002', version: 1 }, at(1))
    await t.run({ action: 'claim', topic: 'Transport' }, at(1))
    await t.run(write, at(2))
    expect(sent('/api/v1/orchestration/attempts/a-1/knowledge/K-0001/replace')).toEqual([[]])
    expect(sent()).toEqual([
      [
        { id: 'K-0001', version: 3 },
        { id: 'K-0005', version: 1 }
      ]
    ])
  })
})
