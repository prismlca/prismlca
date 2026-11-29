import { beforeEach, describe, expect, it, vi } from 'vitest'
import { chat } from '../test/fakeStream'

/**
 * A revision the author asks for: the writer is shown the chapter and the request — not what changed
 * under it — answers with replacements, or declines with the reason, and says whether the chapter now
 * states something else. The answer then goes through the gate and the reader like an update.
 */
vi.mock('../client', async () => (await import('../test/fakeStream')).clientModuleMock())
chat.alwaysDelta = true
chat.defaultUsage = { cost: 0.0001, prompt_tokens: 400 }
chat.defaultFinish = 'stop'

const { readRevise } = await import('./revise')
const { writeSection } = await import('../reportWriter')

const TEXT =
  'Production is the largest phase at {{contribution.groups.0.share_text}}. It is, without any doubt at ' +
  'all, the phase that matters most for the result. Transport follows.'
const REQUEST = 'Shorten the second sentence.'

const brief = {
  kind: 'contribution',
  title: 'Contribution analysis',
  language: 'English',
  prompt: 'Explain the contribution.',
  author_instructions: 'Two short paragraphs at most.',
  placeholders: ['contribution.groups.0.share_text'],
  facts: { contribution: { groups: [{ key: 'Production' }, { key: 'Transport' }] } },
  snapshot_id: 'snap',
  update: {
    text: TEXT,
    printed: TEXT.replace('{{contribution.groups.0.share_text}}', '60.0 %'),
    changes: ['contribution.groups.1 was rank 2 and is now rank 3'],
    open_points: [{ quote: 'Transport follows', problem: 'which transport?' }],
    lookups: [],
    request: REQUEST
  }
}

type Call = { path: string; body: Record<string, unknown> }
let calls: Call[] = []
const api = async (_m: string, path: string, body?: unknown): Promise<unknown> => {
  calls.push({ path, body: (body ?? {}) as Record<string, unknown> })
  if (path.endsWith('/review-brief')) return { printed: String((body as { text: string }).text) }
  return { ok: true, findings: [] }
}
const reply = (o: unknown): { text: string } => ({ text: JSON.stringify(o) })
const SHORTER = {
  old: 'It is, without any doubt at all, the phase that matters most',
  new: 'It matters most'
}

beforeEach(() => {
  calls = []
  chat.rounds = []
  chat.seen.length = 0
})

describe('reading a revision reply', () => {
  it('applies replacements and keeps the writer’s word on what the chapter states', () => {
    expect(readRevise(JSON.stringify({ replacements: [SHORTER], changes_claims: false }), TEXT)).toEqual({
      kind: 'edited',
      text: TEXT.replace(SHORTER.old, SHORTER.new),
      changesClaims: false
    })
  })

  it('counts a change as one that alters a statement unless the writer says otherwise', () => {
    const out = readRevise(JSON.stringify({ replacements: [SHORTER] }), TEXT)
    expect(out.kind === 'edited' && out.changesClaims).toBe(true)
  })

  it('keeps a declined request with the writer’s reason', () => {
    expect(readRevise('{"declined": "The study gives no 2030 figure."}', TEXT)).toEqual({
      kind: 'declined',
      why: 'The study gives no 2030 figure.'
    })
  })

  it('refuses an answer that changes nothing, with the way on', () => {
    const out = readRevise(JSON.stringify({ chapter: TEXT, changes_claims: false }), TEXT)
    expect(out.kind).toBe('refused')
    expect(out.kind === 'refused' && out.error).toMatch(/Carry out the request, or decline it/)
  })
})

describe('a revision run', () => {
  it('shows the writer the request in place of what changed, and reads the result', async () => {
    chat.rounds = [reply({ replacements: [SHORTER], changes_claims: false }), reply({ issues: [] })]
    const out = await writeSection({
      brief,
      model: 'writer-m',
      api,
      checkPath: '/r/sections/s1/proposal',
      reviewModel: 'reader-m',
      reviewPath: '/r/sections/s1/review-brief'
    })
    expect(out.text).toBe(TEXT.replace(SHORTER.old, SHORTER.new))
    expect(out.claimsUnchanged).toBe(true)
    expect(out.review?.reviewer).toBe('reader-m')
    const assignment = String(chat.seen[0].messages[1].content)
    expect(assignment).toContain(REQUEST)
    expect(assignment).toContain('Carry out this request and nothing else')
    // Bounded by the chapter's standing instructions, which stay in the brief.
    expect(assignment).toContain('Two short paragraphs at most.')
    // What changed under the chapter and the reader's old points are an update's business, not this one's.
    expect(assignment).not.toContain('was rank 2 and is now rank 3')
    expect(assignment).not.toContain('which transport?')
    expect(calls.some((c) => c.path.endsWith('/review-brief'))).toBe(true)
  })

  it('keeps the request in force when the writer answers the reader', async () => {
    chat.rounds = [
      reply({ replacements: [SHORTER], changes_claims: false }),
      reply({ issues: [{ quote: 'It matters most', problem: 'Say why.' }] }),
      reply({ replacements: [], disputes: [{ point: 1, why: 'The share above says why.' }] }),
      reply({ points: [{ n: 1, status: 'false_positive' }], issues: [] })
    ]
    await writeSection({
      brief,
      model: 'writer-m',
      api,
      checkPath: '/r/sections/s1/proposal',
      reviewModel: 'reader-m',
      reviewPath: '/r/sections/s1/review-brief'
    })
    const answerTurn = chat.seen[2].messages.at(-1)
    expect(String(answerTurn?.content)).toContain(
      `keeps what the author asked for in this revision — ${REQUEST}`
    )
  })

  it('drops the writer’s word on its claims once the reader had a sentence changed', async () => {
    chat.rounds = [
      reply({ replacements: [SHORTER], changes_claims: false }),
      reply({ issues: [{ quote: 'Transport follows', problem: 'Transport is third now.' }] }),
      reply({ replacements: [{ old: 'Transport follows.', new: 'End of life follows.' }] }),
      reply({ points: [{ n: 1, status: 'resolved' }], issues: [] })
    ]
    const out = await writeSection({
      brief,
      model: 'writer-m',
      api,
      checkPath: '/r/sections/s1/proposal',
      reviewModel: 'reader-m',
      reviewPath: '/r/sections/s1/review-brief'
    })
    expect(out.text).toContain('End of life follows.')
    expect(out.claimsUnchanged).toBeUndefined()
  })

  it('stops at a declined request: nothing checked, the reason kept', async () => {
    chat.rounds = [reply({ declined: 'The data gives no figure for 2030.' })]
    const out = await writeSection({ brief, model: 'writer-m', api, checkPath: '/r/sections/s1/proposal' })
    expect(out.incomplete).toBe(true)
    expect(out.declined).toBe('The data gives no figure for 2030.')
    expect(out.text).toBe(TEXT)
    expect(out.findings[0].kind).toBe('revise_declined')
    expect(calls.filter((c) => c.path.endsWith('/proposal'))).toHaveLength(0)
  })

  it('names a revision, not an update, when its answer cannot be applied twice over', async () => {
    chat.rounds = [{ text: 'I would shorten it.' }, { text: 'Still not JSON.' }]
    const out = await writeSection({ brief, model: 'writer-m', api, checkPath: '/r/sections/s1/proposal' })
    expect(out.findings[0]).toMatchObject({ kind: 'revision_failed' })
    expect(out.findings[0].detail).toMatch(/^The revision could not be applied/)
  })
})
