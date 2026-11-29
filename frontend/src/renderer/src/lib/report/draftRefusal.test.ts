import { describe, expect, it } from 'vitest'
import { draftRefusal } from './draftRefusal'
import { exportRefusal } from './staleness'

describe('a held draft the backend refuses because the report moved', () => {
  it('says what happened, that nothing was stored and that the draft is kept', () => {
    const text = draftRefusal('report_text_moved', 'Interpretation') ?? ''
    expect(text).toContain('earlier wording of “Interpretation”')
    expect(text).toContain('nothing was stored')
    expect(text).toContain('The draft is kept')
    const numbers = draftRefusal('report_snapshot_moved', 'Interpretation') ?? ''
    expect(numbers).toContain('earlier numbers')
    expect(numbers).toContain('The draft is kept')
  })

  it('leaves every other error to its own words', () => {
    expect(draftRefusal('report_section_locked', 'x')).toBeNull()
    expect(draftRefusal(undefined, 'x')).toBeNull()
  })
})

describe('an export the backend refuses', () => {
  it('is the question "Export anyway" answers, by its code', () => {
    expect(exportRefusal({ code: 'report_release_pending' })).toBe('review')
    expect(exportRefusal({ code: 'report_has_gaps' })).toBe('gaps')
    expect(exportRefusal({ code: 'typst_compile_failed' })).toBeNull()
    expect(exportRefusal(new Error('offline'))).toBeNull()
  })
})
