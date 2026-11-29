import { describe, expect, it } from 'vitest'
import { costLine, money, readingLine, reviseBlocker, storeRefusal } from './revise'
import type { ReportSection } from './model'

const section = (over: Partial<ReportSection> = {}): ReportSection =>
  ({ id: 'c1', kind: 'prose', text: 'Packaging carries most of it.', order: 0, ...over }) as ReportSection

const open = (
  over: Parameters<typeof reviseBlocker>[0] = { section: section(), draft: false, busy: false }
) => reviseBlocker(over)

describe('reviseBlocker', () => {
  it('lets a written chapter be revised', () => {
    expect(open()).toBeNull()
    // "check the wording" is no reason to wait: the warning stays standing through a revision.
    expect(
      open({ section: section(), draft: false, busy: false, stale: { remedy: 'review' } as never })
    ).toBeNull()
  })

  it.each([
    [{ section: section({ locked: true }) }, /Locked/],
    [{ section: section({ text: '  ' }) }, /write the chapter first/],
    [{ section: section({ kind: 'datasets' }) }, /made by PrismLCA/],
    [{ busy: true }, /writer is running/],
    [{ draft: true }, /draft/],
    [{ stale: { remedy: 'rewrite' } }, /update it first/]
  ])('says why not: %#', (over, why) => {
    expect(open({ section: section(), draft: false, busy: false, ...(over as object) })).toMatch(why)
  })

  it('waits for an open question to the author', () => {
    const asked = section({
      text: 'T',
      text_version: 'v1',
      ai_review: { text_version: 'v1', questions: [{ id: 'q-1', question: 'In scope?' }], issues: [] }
    } as never)
    expect(open({ section: asked, draft: false, busy: false })).toMatch(/question/)
    expect(
      open({ section: asked, draft: false, busy: false, answers: { 'q-1': { answer: 'Yes' } } as never })
    ).toBeNull()
  })
})

describe('the cost line', () => {
  const estimate = { writer: 'Sonnet', reader: 'Flash', unpriced: [], ceiling: 15 }

  it('says a range, who writes and reads, and where the run stops', () => {
    const line = costLine({ ...estimate, cost: { low: 0.012, typical: 0.031 } })
    expect(line).toBe(
      'Estimated cost: about $0.01 to $0.03 — Sonnet writes, Flash reads. Lookups or a longer exchange ' +
        'between the two cost more. A run stops at $15 (Settings → AI → Limits).'
    )
  })

  it('says one figure when both ends round alike, and under a cent rather than nothing', () => {
    expect(costLine({ ...estimate, cost: { low: 0.021, typical: 0.024 } })).toMatch(
      /^Estimated cost: about \$0.02 —/
    )
    expect(costLine({ ...estimate, cost: { low: 0.002, typical: 0.004 } })).toMatch(
      /^Estimated cost: under \$0.01 —/
    )
    expect(costLine({ ...estimate, cost: { low: 0.004, typical: 0.02 } })).toMatch(
      /^Estimated cost: up to about \$0.02 —/
    )
    expect(money(0.0049)).toBe('under $0.01')
  })

  it('names the model without a price instead of guessing', () => {
    expect(costLine({ ...estimate, cost: null, unpriced: ['Flash'], ceiling: 0 })).toBe(
      'The cost cannot be estimated: no price is known for Flash. Sonnet writes, Flash reads.'
    )
  })
})

describe('what the reader made of it', () => {
  const issue = (status: string) => ({ quote: 'q', problem: 'p', status }) as never

  it('counts the points it settled and the ones it left open', () => {
    expect(
      readingLine({
        reviewer: 'Flash',
        rounds: 2,
        issues: [issue('fixed'), issue('open')],
        questions: [],
        hints: {}
      })
    ).toBe('Read by Flash: 1 point settled, 1 still open — kept with the chapter for you.')
  })

  it('says when it had nothing to object to, and names its questions', () => {
    expect(
      readingLine({
        reviewer: 'Flash',
        rounds: 1,
        issues: [],
        questions: [{ id: 'q', question: '?' }] as never,
        hints: {}
      })
    ).toBe('Read by Flash: nothing to object to, and 1 question for you.')
  })

  it('does not pretend a reading that did not happen', () => {
    expect(readingLine(null)).toMatch(/No second reader/)
  })
})

describe('a store refused because the report moved', () => {
  it('says what happened and that nothing was stored', () => {
    expect(storeRefusal('report_text_moved')).toMatch(/chapter was changed.*nothing was stored/)
    expect(storeRefusal('report_snapshot_moved')).toMatch(/numbers changed.*nothing was stored/)
    expect(storeRefusal('anything_else')).toBeNull()
  })
})
