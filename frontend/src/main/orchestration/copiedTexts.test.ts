import { describe, expect, it } from 'vitest'

import { createToolSession } from '../ai/execute'
import { RESULT_BASE_CHARS } from '../ai/resultBudget'
import type { ToolCtx } from '../ai/tools/context'
import { TOOL_BY_NAME } from '../ai/tools/index'
import { copiedTextsFirst, copiedTextsNotices, MAX_PARTS } from './copiedTexts'
import type { CopiedText } from './consistencyRecords'
import { fakeBackend, Refusal } from './test/fakeBackend'

const TEXTS: CopiedText[] = [
  { kind: 'process', name: 'Filling', code: 'p1', sentences: ['One filled bottle.', 'Heat from gas.'] },
  {
    kind: 'exchange',
    name: 'perfume',
    process: 'Mixing',
    code: 'p2',
    exchange: 'u7',
    sentences: ['Limonene.']
  },
  { kind: 'parameter', name: 'm_cap', sentences: ['Mass of the cap.'] },
  { kind: 'study', name: 'limitations', sentences: ['The pump is a proxy.'] }
]
const COPIED = 'GET /api/v1/orchestration/tasks/t-1/copied-texts'
const LOG = 'GET /api/v1/provenance/review'
const backend = (copied: () => unknown, log: () => unknown = () => []) =>
  fakeBackend({ [COPIED]: copied, [LOG]: log })

describe('the copied sentences before the first review', () => {
  it('are listed with the place each stands in, as the tools name it', () => {
    const [text, ...more] = copiedTextsNotices('Shampoo 500 ml', TEXTS)
    expect(more).toEqual([])
    expect(text).toContain('5 sentence(s)')
    expect(text).toContain('- process “Filling” (code p1): “One filled bottle.” “Heat from gas.”')
    expect(text).toContain('- input “perfume” of process “Mixing” (code p2, exchange u7): “Limonene.”')
    expect(text).toContain('- parameter m_cap: “Mass of the cap.”')
    expect(text).toContain('- study, limitations: “The pump is a proxy.”')
    expect(text).toContain('leave it exactly as it is')
  })

  it('come once per attempt, and not after a review of the same chat', async () => {
    const found = () => ({ original: 'Shampoo 500 ml', texts: TEXTS })
    const first = copiedTextsFirst(backend(found).api, 't-1')
    expect(await first('Shampoo 250 ml', { chatId: 'c-1' })).toContain('Shampoo 500 ml')
    expect(await first('Shampoo 250 ml', { chatId: 'c-1' })).toBeNull()
    const log = (): unknown => [{ id: 'r', review: '[F1] The lid.', chat: 'c-1' }]
    expect(await copiedTextsFirst(backend(found, log).api, 't-1')('m', { chatId: 'c-1' })).toBeNull()
    // Another chat's review is not this worker's.
    expect(await copiedTextsFirst(backend(found, log).api, 't-1')('m', { chatId: 'c-2' })).not.toBeNull()
  })

  const long = (n: number): CopiedText[] =>
    Array.from({ length: n }, (_, i) => ({
      kind: 'parameter',
      name: `p_${i}_`,
      sentences: [`${i} ${'x'.repeat(500)}`]
    }))

  it('come in two parts when the list is longer than a tool answer may be, and say what they leave out', () => {
    const two = copiedTextsNotices('Shampoo 500 ml', long(60))
    expect(two).toHaveLength(2)
    for (const t of long(60)) expect(two.filter((p) => p.includes(`parameter ${t.name}:`))).toHaveLength(1)
    expect(two[0]).toContain('the next part comes then')
    expect(two[1]).toContain('it runs then')
    expect(two[1]).not.toContain('not listed')

    const more = copiedTextsNotices('Shampoo 500 ml', long(200))
    expect(more).toHaveLength(MAX_PARTS)
    const listed = more.join('').match(/parameter p_/g)!.length
    expect(more[1]).toContain(`${200 - listed} more are not listed`)
  })

  it('stay below what a tool answer may be, however long one text is', () => {
    const one: CopiedText = {
      kind: 'parameter',
      name: 'm',
      sentences: Array.from({ length: 100 }, (_, i) => `${i} ${'"'.repeat(5_000)}`)
    }
    const parts = copiedTextsNotices('Shampoo 500 ml', [one])
    expect(parts.length).toBeGreaterThan(1)
    for (const part of parts) {
      // As review_model answers with it: the quotes are escaped there.
      expect(JSON.stringify({ not_reviewed_yet: part }).length).toBeLessThan(RESULT_BASE_CHARS)
      expect(part).toContain('- parameter m: “')
    }
  })

  it('come again when the model has not read them', async () => {
    const { api } = backend(() => ({ original: 'Shampoo 500 ml', texts: long(60) }))
    const next = copiedTextsFirst(api, 't-1')
    const first = await next('m', { round: 4 })
    expect(first).toContain('part 1 of 2')
    // Asked again in the same reply, before the answer was read.
    expect(await next('m', { round: 4 })).toBe(first)
    // The loop dropped round 4's answers to fit the context.
    expect(await next('m', { round: 5, unreadRounds: [4] })).toBe(first)
    expect(await next('m', { round: 6, unreadRounds: [4] })).toContain('last part')
    expect(await next('m', { round: 7, unreadRounds: [4] })).toBeNull()
    expect(await next('m', { round: 8, unreadRounds: [4] })).toBeNull()
  })

  it('are none for a model that is no copy, or that kept nothing', async () => {
    const none = backend(() => ({ original: null, texts: [] }))
    expect(await copiedTextsFirst(none.api, 't-1')('m', { chatId: 'c-1' })).toBeNull()
    const clean = backend(() => ({ original: 'Shampoo 500 ml', texts: [] }))
    expect(await copiedTextsFirst(clean.api, 't-1')('m', { chatId: 'c-1' })).toBeNull()
  })
})

describe('review_model with something to look through first', () => {
  const run = async (beforeReview: ToolCtx['beforeReview'], args = {}) => {
    let reviews = 0
    const ctx: ToolCtx = {
      api: async (method) => (method === 'POST' ? { id: 'r1' } : {}),
      ui: async () => ({}),
      activeDb: 'm',
      chatId: 'c-1',
      beforeReview,
      review: async () => (
        reviews++,
        { text: '[F1] The lid.', outcome: 'ok', reasoning_chars: 0, attempts: 1, ms: 1 }
      )
    }
    const out = [1, 2].map(
      () => async () => JSON.parse((await TOOL_BY_NAME.review_model.run(args, ctx)) as string)
    )
    return { answers: [await out[0](), await out[1]()], reviews: () => reviews }
  }

  it('answers with it instead of a review, and reviews on the next call', async () => {
    const { api } = backend(() => ({ original: 'Shampoo 500 ml', texts: TEXTS }))
    const { answers, reviews } = await run(copiedTextsFirst(api, 't-1'))
    expect(answers[0].not_reviewed_yet).toContain('One filled bottle.')
    expect(answers[0].review).toBeUndefined()
    expect(answers[1].review).toBe('[F1] The lid.')
    expect(reviews()).toBe(1)
  })

  it('reviews within the calls a session allows with the same arguments', async () => {
    const texts: CopiedText[] = Array.from({ length: 300 }, (_, i) => ({
      kind: 'parameter',
      name: `p${i}`,
      sentences: [`${i} ${'x'.repeat(500)}`]
    }))
    let reviews = 0
    const session = createToolSession({
      apiRaw: async (method) => ({ status: 200, body: method === 'POST' ? { id: 'r1' } : {} }),
      headers: () => ({}),
      ui: async () => ({}),
      activeDb: 'm',
      review: async () => (
        reviews++,
        { text: '[F1] The lid.', outcome: 'ok', reasoning_chars: 0, attempts: 1, ms: 1 }
      )
    })
    session.ctx.beforeReview = copiedTextsFirst(
      backend(() => ({ original: 'Shampoo 500 ml', texts })).api,
      't-1'
    )
    for (let i = 0; i <= MAX_PARTS; i++) {
      expect(reviews).toBe(0)
      session.ctx.round = i
      await session.run('review_model', '{}')
    }
    expect(reviews).toBe(1)
  })

  it('reviews at once when the list cannot be read', async () => {
    const { api } = backend(() => {
      throw new Refusal(500, 'broken')
    })
    expect((await run(copiedTextsFirst(api, 't-1'))).reviews()).toBe(2)
  })

  it('records outcomes without asking', async () => {
    const asked: string[] = []
    await run(async (db) => (asked.push(db), 'look'), {
      resolutions: [{ finding: 'F1', resolution: 'fixed' }]
    })
    expect(asked).toEqual([])
  })
})
