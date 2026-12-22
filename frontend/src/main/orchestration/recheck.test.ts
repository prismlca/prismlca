/**
 * A knowledge re-check in the main process: its worker is handed the entries in the briefing, the knowledge base
 * is read only for it, its finish carries an answer per entry, and what it read goes with the publish.
 */
import { describe, expect, it } from 'vitest'

import type { ToolCtx } from '../ai/tools'
import { batchRules } from './batchPolicy'
import { KnowledgeShown } from './knowledgeShown'
import type { Briefing } from './runRecords'
import { Refusal, fakeBackend } from './test/fakeBackend'
import { READ_ONLY, orchestrationTool } from './tool'
import { workOrderBlock, type WorkOrderBrief } from './workOrderBriefing'

const rules: Briefing['rules'] = { rev: 1, rules: [], skills: [] }
const at = (round?: number) => ({ activeDb: 'Shampoo', round }) as unknown as ToolCtx
const O = '/api/v1/orchestration'
const cap = {
  id: 'K-0012',
  version: 1,
  topic: 'Cap material',
  statement: 'Caps are PP.',
  scope: { family: 'Shampoo' }
}
const pump = {
  id: 'K-0013',
  version: 2,
  topic: 'Pump weight',
  statement: 'A pump weighs 5 g.',
  key: 'pump.mass',
  value: 5,
  unit: 'g',
  estimated: true,
  scope: { family: '', material: 'PP' }
}

function recheckTool(routes: Parameters<typeof fakeBackend>[0], shown = new KnowledgeShown()) {
  const { api, seen } = fakeBackend(routes)
  const tool = orchestrationTool({
    api,
    taskId: 't-1',
    attemptId: 'a-1',
    rules,
    family: 'Shampoo',
    knowledge: true,
    sharePrecedents: true,
    shown,
    recheck: [
      { id: 'K-0012', version: 1 },
      { id: 'K-0013', version: 2 }
    ]
  })
  return { tool, seen }
}

const done = {
  action: 'finish',
  status: 'done',
  summary: 'Checked.',
  self_score: 70,
  self_reason: 'ok'
}

describe('a knowledge re-check', () => {
  it('refuses to write, correct or claim, and says how a wrong entry is answered instead', async () => {
    const { tool, seen } = recheckTool({})
    for (const action of ['knowledge_write', 'knowledge_replace', 'claim'])
      expect(await tool.run({ action, topic: 'Cap colour', statement: 'White.' }, at(1))).toBe(READ_ONLY)
    expect(seen).toEqual([])
    expect(READ_ONLY).toContain('"unclear"')
  })

  it('sends an answer per entry with the finish, and leaves out what is none', async () => {
    const { tool, seen } = recheckTool({
      [`POST ${O}/attempts/a-1/finish`]: () => ({ recorded: true, status: 'done' })
    })
    const knowledge = [
      { id: 'k-0012', version: 1, result: 'applied', reason: 'PP cap set.' },
      { id: 'K-0013', version: 2, result: 'maybe', reason: 'not a result' },
      { id: 'K-0013', version: 2, result: 'not_applicable', reason: 'No pump.' }
    ]
    const out = await tool.run({ ...done, knowledge }, at(3))
    expect(out).toMatchObject({ terminal: true })
    expect((seen[0].body as { knowledge: unknown }).knowledge).toEqual([
      { id: 'K-0012', version: 1, result: 'applied', reason: 'PP cap set.' },
      { id: 'K-0013', version: 2, result: 'not_applicable', reason: 'No pump.' }
    ])
  })

  it('hands the backend’s sentence back when an entry is not answered, and the attempt goes on', async () => {
    const said = 'Answer every knowledge entry you were handed … Not answered: K-0013 v2.'
    const { tool } = recheckTool({
      [`POST ${O}/attempts/a-1/finish`]: () => {
        throw new Refusal(409, said, 'finish_knowledge_unanswered')
      }
    })
    expect(await tool.run({ ...done, knowledge: [] }, at(2))).toBe(said)
  })

  it('sends no answers outside a re-check', async () => {
    const { api, seen } = fakeBackend({
      [`POST ${O}/attempts/a-1/finish`]: () => ({ recorded: true, status: 'done' })
    })
    const tool = orchestrationTool({
      api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules,
      family: 'Shampoo',
      knowledge: true,
      sharePrecedents: true
    })
    await tool.run({ ...done, knowledge: [{ id: 'K-0012', version: 1, result: 'applied' }] }, at(1))
    expect(seen[0].body).not.toHaveProperty('knowledge')
  })

  it('records what the attempt had read when it finished, not what came in the finishing round', async () => {
    const shown = new KnowledgeShown([cap])
    const { tool } = recheckTool(
      {
        [`GET ${O}/tasks/t-1/knowledge`]: () => ({ entries: [pump] }),
        [`POST ${O}/attempts/a-1/finish`]: () => ({ recorded: true, status: 'done' })
      },
      shown
    )
    await tool.run({ action: 'knowledge_search', query: 'pump' }, at(2))
    await tool.run(done, at(2))
    expect(shown.atFinish()).toEqual([{ id: 'K-0012', version: 1 }])
  })

  it('records nothing of a round the loop dropped before the model read it, even when finish comes next', async () => {
    const shown = new KnowledgeShown([cap])
    const { tool } = recheckTool(
      {
        [`GET ${O}/tasks/t-1/knowledge`]: () => ({ entries: [pump] }),
        [`POST ${O}/attempts/a-1/finish`]: () => ({ recorded: true, status: 'done' })
      },
      shown
    )
    await tool.run({ action: 'knowledge_search', query: 'pump' }, at(2))
    await tool.run(done, { ...at(3), unreadRounds: [2] } as unknown as ToolCtx)
    expect(shown.atFinish()).toEqual([{ id: 'K-0012', version: 1 }])
  })

  it('reads only in its rules, and shares nothing', () => {
    const recheck = batchRules({
      knowledge: true,
      sharePrecedents: true,
      recheck: [{ id: 'K-0012', version: 1 }]
    })
    expect(recheck).toContain('read only in this run')
    expect(recheck).not.toContain('Share what the other products will need')
    expect(batchRules({ knowledge: true, sharePrecedents: true })).toContain('Share what the other products')
  })

  it('lists every entry in full with how each is answered', () => {
    const w: WorkOrderBrief = {
      title: 'Newer knowledge',
      intent: 'Check each model.',
      origin: 'knowledge',
      plan: null,
      question: null,
      found: [],
      ops: [],
      product_changes: [],
      knowledge: [cap, pump]
    }
    const block = workOrderBlock(w, 'Shampoo Mild')
    expect(block).toContain('<work_order origin="knowledge">')
    expect(block).toContain('- K-0012 (v1) Cap material: Caps are PP.')
    expect(block).toContain(
      '- K-0013 (v2) Pump weight: A pump weighs 5 g. [pump.mass = 5 g; an estimate; every family; only for material PP]'
    )
    for (const result of ['"applied"', '"satisfied"', '"not_applicable"', '"unclear"'])
      expect(block).toContain(result)
    expect(block).toContain('knowledge: [{id, version, result, reason, conflicts_with?}]')
    expect(block).not.toContain('finish with status "deferred"')
    expect(block).not.toContain("A person's note")
    const noted = workOrderBlock(
      { ...w, knowledge: [{ ...cap, notes: [{ other: 'K-0005', note: 'K-0005 for pouches only.' }] }, pump] },
      'Shampoo Mild'
    )
    expect(noted).toContain("  A person's note on K-0012 and K-0005: both hold. K-0005 for pouches only.")
    expect(noted).toContain('follow it')
  })

  it('sends what an unclear entry contradicts, one name on its own as a list, and nothing when none is named', async () => {
    const { tool, seen } = recheckTool({
      [`POST ${O}/attempts/a-1/finish`]: () => ({ recorded: true, status: 'done' })
    })
    const unclear = { version: 1, result: 'unclear', reason: 'Two things.' }
    const knowledge = [
      { id: 'K-0012', ...unclear, conflicts_with: 'K-0005' },
      { id: 'K-0013', ...unclear, conflicts_with: ['profile: system boundary', ' ', 7] },
      { id: 'K-0014', ...unclear, conflicts_with: [] }
    ]
    await tool.run({ ...done, knowledge }, at(3))
    expect((seen[0].body as { knowledge: unknown }).knowledge).toEqual([
      { id: 'K-0012', ...unclear, conflicts_with: ['K-0005'] },
      { id: 'K-0013', ...unclear, conflicts_with: ['profile: system boundary'] },
      { id: 'K-0014', ...unclear }
    ])
  })
})
