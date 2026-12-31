import { describe, expect, it } from 'vitest'

import { validateToolArgs } from '../ai/argSchema'
import type { ToolCtx } from '../ai/tools'
import { briefingText } from './briefing'
import { CopiedConcerns, copiedConcernsBlock } from './copiedConcerns'
import { precedentBlock } from './precedentBriefing'
import type { Briefing } from './runRecords'
import { fakeBackend } from './test/fakeBackend'
import { orchestrationTool } from './tool'

/** What was doubted about a copied model reaches the worker of the copy, and its answers go with its finish. */

const TWO = ['The wax dataset is a proxy.', 'The glass share is a guess.']
const ctx = {} as ToolCtx
const briefing = (over: Partial<Briefing> = {}): Briefing => ({
  run: { id: 'run-2', title: 'Rules of December', settings: {} },
  task: { id: 't-2', attempts: 0, chat_id: null },
  product: { id: 'p-1', key: 'A-100', revision: 'rev-1', fields: { name: 'Shampoo 250 ml' }, provenance: {} },
  profile: { rev: 2, body: { methods: [['EF v3.1', 'climate change', 'GWP100']] } },
  rules: { rev: 2, rules: [{ id: 'R1', text: 'Glass is 30 % recycled.' }], skills: [] },
  family: { key: null, path: [] },
  knowledge: [],
  previous_attempt: null,
  ...over
})

const finish = { action: 'finish', status: 'done', summary: 'Built.', self_score: 70 }

function worker(copied?: CopiedConcerns) {
  const { api, seen } = fakeBackend({
    'POST /api/v1/orchestration/attempts/a-1/finish': (b) => ({ recorded: true, status: b.status })
  })
  const tool = orchestrationTool({
    api,
    taskId: 't-1',
    attemptId: 'a-1',
    rules: briefing().rules,
    family: null,
    knowledge: true,
    sharePrecedents: true,
    copiedConcerns: copied
  })
  return { tool, sent: () => seen.map((s) => s.body as Record<string, unknown>) }
}

describe('the briefing of a copy', () => {
  const start = {
    strategy: 'copy' as const,
    reason: 'A copy.',
    precedent: {
      binding_id: 'b-0',
      database: 'Candle L',
      product: 'Candle L',
      family: 'Candle',
      state: 'accepted',
      near_duplicate: false,
      concerns: TWO
    }
  }

  it('numbers the concerns, for the first attempt and a later one, and says nothing without any', () => {
    const first = briefing({ previous_attempt: null, start, copied_concerns: TWO })
    expect(briefingText(first, { model: 'Candle S', capUsd: 2 })).toContain(
      `1. ${TWO[0]}\n2. ${TWO[1]}\nWhen your model is complete`
    )
    const later = {
      ...first,
      previous_attempt: {
        id: 'a-0',
        n: 1,
        turn_id: 'o',
        state: 'ended',
        outcome: 'error',
        finish_status: null,
        finish: null,
        gate_report: null,
        answers: []
      }
    }
    const modelNow = { processes: [], links: 0, backgroundLinks: 0, reference: [], parameters: [] }
    expect(briefingText(later, { model: 'Candle S', capUsd: 2, modelNow })).toContain(`2. ${TWO[1]}`)
    expect(briefingText({ ...first, copied_concerns: [] }, { model: 'Candle S', capUsd: 2 })).not.toContain(
      'copied_concerns'
    )
    expect(copiedConcernsBlock(undefined)).toEqual([])
  })

  it('shows them as reading to a model built new beside the other', () => {
    expect(precedentBlock({ ...start, strategy: 'new' }, 'Wax and glass.')).toContain(`- ${TWO[0]}`)
  })
})

describe('finish of a copy', () => {
  it('records each answer, and takes an empty list of concerns when all are settled', async () => {
    const { tool, sent } = worker(new CopiedConcerns(TWO))
    const settled = [
      { n: 2, result: 'settled', reason: 'The list gives the glass mass.' },
      { n: 1, result: 'settled', reason: 'This one is of beeswax.' }
    ]
    expect(await tool.run({ ...finish, concerns: [], copied_concerns: settled }, ctx)).toMatchObject({
      terminal: true
    })
    expect(sent()).toHaveLength(1)
    expect(sent()[0]).toMatchObject({
      concerns: [],
      copied_concerns: [
        { concern: TWO[0], result: 'settled', reason: 'This one is of beeswax.' },
        { concern: TWO[1], result: 'settled', reason: 'The list gives the glass mass.' }
      ]
    })
  })

  it('asks once for what has no answer, a settled one without its reason included, and then lets it through', async () => {
    const { tool, sent } = worker(new CopiedConcerns(TWO))
    const args = {
      ...finish,
      concerns: ['The wax is a proxy.'],
      copied_concerns: [
        { n: 1, result: 'holds' },
        { n: 2, result: 'settled' }
      ]
    }
    const asked = await tool.run(args, ctx)
    expect(asked).toContain(`2. ${TWO[1]}`)
    expect(asked).not.toContain(TWO[0])
    expect(sent()).toHaveLength(0)
    expect(await tool.run(args, ctx)).toMatchObject({ terminal: true })
    expect(sent()[0].copied_concerns).toEqual([
      { concern: TWO[0], result: 'holds', reason: '' },
      { concern: TWO[1], result: 'unanswered', reason: '' }
    ])
  })

  it('takes a finish as it is in the last round, where nobody would read the question', async () => {
    const { tool, sent } = worker(new CopiedConcerns([TWO[0]]))
    expect(await tool.run(finish, { ...ctx, lastRound: true })).toMatchObject({ terminal: true })
    expect(sent()[0].copied_concerns).toEqual([{ concern: TWO[0], result: 'unanswered', reason: '' }])
  })

  it('asks for the sentence of one that holds while the worker names none', async () => {
    const { tool } = worker(new CopiedConcerns([TWO[0]]))
    const asked = await tool.run(
      { ...finish, concerns: [], copied_concerns: [{ n: 1, result: 'holds' }] },
      ctx
    )
    expect(asked).toContain('concerns is empty')
    expect(asked).not.toContain('have no answer')
  })

  it('asks nothing of a model handed in unfinished, of a discarded copy, or of one that is no copy', async () => {
    const waiting = worker(new CopiedConcerns(TWO))
    expect(await waiting.tool.run({ ...finish, status: 'waiting' }, ctx)).toMatchObject({ terminal: true })
    const lifted = new CopiedConcerns(TWO)
    lifted.lift()
    const discarded = worker(lifted)
    expect(await discarded.tool.run(finish, ctx)).toMatchObject({ terminal: true })
    expect(discarded.sent()[0].copied_concerns).toEqual([])
    const own = worker()
    expect(await own.tool.run(finish, ctx)).toMatchObject({ terminal: true })
    expect(own.sent()[0]).not.toHaveProperty('copied_concerns')
  })

  it('takes the answers by its schema', () => {
    const { function: f } = worker().tool.spec
    const problem = (copied_concerns: unknown): string | null =>
      validateToolArgs(f.name, f.parameters, { ...finish, copied_concerns })
    expect(problem([{ n: 1, result: 'holds' }])).toBeNull()
    expect(problem([{ n: 1, result: 'gone' }])).not.toBeNull()
  })
})
