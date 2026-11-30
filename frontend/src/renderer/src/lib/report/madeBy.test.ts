import { describe, expect, it } from 'vitest'
import { addedBy, localMinute, outsideHand, outsideLine, wordingLine } from './madeBy'
import type { ReportSection } from './model'

const chapter = (patch: Partial<ReportSection>): ReportSection =>
  ({ id: 's1', kind: 'prose', title: '', order: 0, locked: false, text: 'Text.', ...patch }) as ReportSection

describe('whose wording a chapter carries', () => {
  it('says "Written by" for a chapter the client wrote from empty', () => {
    const at = '2026-11-28T18:00:00.000000+00:00'
    expect(
      outsideHand(
        chapter({
          source: 'ai',
          client: 'Codex 0.153',
          generated_at: at,
          changed: { by: 'client', name: 'Codex 0.153', at }
        })
      )
    ).toBe('Written by Codex 0.153')
  })

  it('says "Edited by" when the client changed a chapter somebody else wrote', () => {
    const changed = { by: 'client' as const, name: 'Claude Code', at: '2026-11-28T19:00:00.000000+00:00' }
    // A model's chapter keeps its model; a hand-written one keeps the day it was written, or none.
    expect(
      outsideHand(
        chapter({
          source: 'ai',
          model: 'writer-x',
          generated_at: '2026-11-28T18:00:00.000000+00:00',
          changed
        })
      )
    ).toBe('Edited by Claude Code')
    expect(outsideHand(chapter({ source: 'ai', generated_at: null, changed }))).toBe('Edited by Claude Code')
  })

  it('says nothing once the wording is the author’s or a model’s again, or the chapter is empty', () => {
    expect(outsideHand(chapter({ client: 'Codex', changed: { by: 'author', name: null } }))).toBeNull()
    expect(outsideHand(chapter({ model: 'writer-x', changed: { by: 'model', name: 'writer-x' } }))).toBeNull()
    expect(outsideHand(chapter({}))).toBeNull()
    expect(outsideHand(chapter({ text: ' ', changed: { by: 'client', name: 'Codex' } }))).toBeNull()
  })

  it('says who added a chapter while it is empty, and whose text it is once it has one', () => {
    const added = { by: 'client' as const, name: 'Codex', at: '2026-11-28T18:00:00.000000+00:00' }
    expect(addedBy(chapter({ text: '', added }))).toBe('Added by Codex')
    expect(outsideLine(chapter({ text: '', added }))).toBe('Added by Codex')
    // The author wrote into it: the chapter is theirs, and the list says nothing.
    expect(outsideLine(chapter({ text: 'By hand.', added }))).toBeNull()
    expect(
      outsideLine(chapter({ text: 'Text.', added, generated_at: added.at, source: 'ai', changed: added }))
    ).toBe('Written by Codex')
    expect(addedBy(chapter({ text: '' }))).toBeNull()
    expect(addedBy(chapter({ text: '', added: { by: 'client', name: null } }))).toBe(
      'Added by an external agent'
    )
  })

  it('falls back when the change carries no name', () => {
    expect(outsideHand(chapter({ changed: { by: 'client', name: null } }))).toBe(
      'Edited by an external agent'
    )
  })

  it('dates the foot line by the client’s change, and a chapter of the app’s by when it was written', () => {
    const changed = { by: 'client' as const, name: 'Codex', at: '2026-11-28T19:30:00.000000+00:00' }
    expect(
      wordingLine(
        chapter({ source: 'ai', model: 'writer-x', generated_at: '2026-11-28T18:00:00+00:00', changed })
      )
    ).toBe(`Edited by Codex · ${localMinute('2026-11-28T19:30:00+00:00')}`)
    expect(wordingLine(chapter({ source: 'ai', generated_at: '2026-11-28T18:00:00+00:00' }))).toBe(
      `Written by the assistant · ${localMinute('2026-11-28T18:00:00+00:00')}`
    )
    expect(wordingLine(chapter({ source: 'user', generated_at: null }))).toBe('Written by you')
    expect(wordingLine(chapter({ source: null }))).toBeNull()
  })

  it('prints a stamp on the reader’s clock, not on the one it was stored on', () => {
    // A stamp without an offset is local by definition: whatever the machine's zone, it reads back as written.
    expect(localMinute('2026-11-28T19:30:00')).toBe('2026-11-28 19:30')
    // One with an offset is a moment, and the same moment whichever offset names it.
    expect(localMinute('2026-11-28T19:30:00+00:00')).toBe(localMinute('2026-11-28T21:30:00+02:00'))
    const utc = new Date('2026-11-28T19:30:00+00:00')
    expect(localMinute('2026-11-28T19:30:00+00:00').slice(11, 13)).toBe(
      String(utc.getHours()).padStart(2, '0')
    )
    // An unreadable stamp is shown as it is rather than as "NaN".
    expect(localMinute('some day')).toBe('some day')
  })
})
