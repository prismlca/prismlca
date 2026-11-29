import { describe, expect, it } from 'vitest'
import { earlierWordings, revisionLabel, revisionMaker, revisionOpening } from './revisions'
import type { ReportSection } from './model'

const chapter = (text: string, revisions: ReportSection['revisions']): ReportSection =>
  ({ id: 's1', kind: 'prose', title: '', text, revisions }) as unknown as ReportSection

describe('the earlier wordings of a chapter', () => {
  it('offers every kept wording except the one the chapter has now', () => {
    const section = chapter('Now.', [
      { text: 'Second.' },
      { text: 'Now.' },
      { text: '  ' },
      { text: 'First.' }
    ])
    expect(earlierWordings(section).map((r) => r.text)).toEqual(['Second.', 'First.'])
    expect(earlierWordings(chapter('Now.', undefined))).toEqual([])
  })

  it('names who made a wording, and nobody when that was never recorded', () => {
    expect(revisionMaker({ text: 'x', by: { by: 'author' } })).toBe('by you')
    expect(revisionMaker({ text: 'x', by: { by: 'model', name: 'writer-x' } })).toBe(
      'by the assistant (writer-x)'
    )
    expect(revisionMaker({ text: 'x', by: { by: 'model' } })).toBe('by the assistant')
    expect(revisionMaker({ text: 'x', by: { by: 'client', name: 'Some client' } })).toBe('by Some client')
    expect(revisionMaker({ text: 'x' })).toBe('')
  })

  it('labels a wording by when it was replaced, who made it, its length and how it begins', () => {
    const label = revisionLabel({
      text: 'Three words here.',
      at: '2026-11-28T18:30:00+00:00',
      by: { by: 'model', name: 'writer-x' }
    })
    expect(label).toMatch(
      /^Until \d{1,2} Nov 2026, \d{2}:\d{2} · by the assistant \(writer-x\) · 3 words · “Three words here\.”$/
    )
    // A wording kept before the list existed has a time at most; an unreadable stamp is left out.
    expect(revisionLabel({ text: 'One.', at: 'not a date' })).toBe('1 word · “One.”')
    // Two wordings replaced in the same minute are told apart by their opening, cut at a word.
    const long =
      'Packaging dominates the climate result of the bottle\nacross every scenario that was looked at.'
    expect(revisionOpening({ text: long })).toBe('Packaging dominates the climate result of…')
  })
})
