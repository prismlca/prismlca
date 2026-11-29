import { describe, expect, it } from 'vitest'
import { changedPassages, sentences } from './sentenceDiff'

describe('sentences', () => {
  it('keeps a placeholder and a decimal inside their sentence', () => {
    expect(sentences('Packaging carries {{hotspots.0.share_text}} of 1.5 kg. Transport follows.')).toEqual([
      'Packaging carries {{hotspots.0.share_text}} of 1.5 kg.',
      'Transport follows.'
    ])
  })

  it('splits paragraphs too', () => {
    expect(sentences('One\n\nTwo')).toEqual(['One', 'Two'])
  })
})

describe('changedPassages', () => {
  it('pairs a changed sentence with the one it replaces and leaves the rest out', () => {
    const before = 'A stays. B is long and winding. C stays.'
    const after = 'A stays. B is short. C stays.'
    expect(changedPassages(before, after)).toEqual([
      { before: 'B is long and winding.', after: 'B is short.' }
    ])
  })

  it('joins neighbouring changes into one passage and keeps separate ones apart', () => {
    const before = 'A. B. C. D. E.'
    const after = 'A. B2. C2. D. E2.'
    expect(changedPassages(before, after)).toEqual([
      { before: 'B. C.', after: 'B2. C2.' },
      { before: 'E.', after: 'E2.' }
    ])
  })

  it('shows a removed sentence and an added one with an empty side', () => {
    expect(changedPassages('A. B. C.', 'A. C.')).toEqual([{ before: 'B.', after: '' }])
    expect(changedPassages('A. C.', 'A. B. C.')).toEqual([{ before: '', after: 'B.' }])
  })

  it('finds nothing in two equal texts', () => {
    expect(changedPassages('A. B.', 'A.  B.')).toEqual([])
  })
})
