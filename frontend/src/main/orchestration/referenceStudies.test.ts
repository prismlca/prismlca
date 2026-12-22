import { describe, expect, it } from 'vitest'

import { CitationBook } from '../ai/citationBook'
import { bareDoi, judgeAnswer } from './referenceStudies'
import { researchQuestion } from './referencePrompt'

const study = (extra: Record<string, unknown> = {}): Record<string, unknown> => ({
  citation: 'Golsteijn et al. (2015) Int J LCA 20',
  url: 'https://link.example.org/article/10.1007/s11367-015-0949-2',
  doi: '10.1007/s11367-015-0949-2',
  year: 2015,
  indicator: 'climate change',
  boundary: 'cradle-to-grave',
  functional_unit: '1 l shampoo',
  value: 4.8,
  value_high: null,
  unit: 'kg CO2-eq',
  boundary_share: 1,
  to_basis: [{ basis: 'l', factor: 1, how: 'per litre as published' }],
  comparable: true,
  source_class: 'official',
  confidence: 'high',
  ...extra
})

const book = (...urls: string[]): CitationBook => {
  const b = new CitationBook()
  b.add(urls.map((url) => ({ url })))
  return b
}

describe('judging a family’s studies', () => {
  /** Three studies at three delivered pages, each a different kind of fit to the profile's boundary. */
  const fits = (...kinds: Array<{ fit: string; value: number; high?: number; share?: number }>) =>
    judgeAnswer(
      {
        studies: kinds.map((k, i) =>
          study({
            citation: `Author${i} (${2010 + i}) Study`,
            url: `https://site${i}.example.org/lca.pdf`,
            doi: '',
            year: 2010 + i,
            value: k.value,
            value_high: k.high ?? null,
            boundary_fit: k.fit,
            boundary_differs:
              k.fit === 'wider' ? 'transport to the shop' : k.fit === 'narrower' ? 'packaging' : '',
            boundary_share: k.share ?? 1
          })
        )
      },
      ['l'],
      'kg CO2-Eq',
      book(...kinds.map((_, i) => `https://site${i}.example.org/lca.pdf`)),
      []
    )

  it('counts a wider boundary as an upper bound and a narrower one as a lower bound, never guessing a cut', () => {
    const out = fits(
      { fit: 'wider', value: 0.22 },
      { fit: 'narrower', value: 0.034 },
      { fit: 'matches', value: 0.1 }
    )
    expect(out.studies.map((s) => s.verdict)).toEqual([
      'Counted as an upper bound (wider boundary: transport to the shop).',
      'Counted as a lower bound (narrower boundary: packaging).',
      'Counted.'
    ])
    expect(out.ranges).toEqual([
      { basis: 'l', low: 0.034, high: 0.22, n: 3, unit: 'kg CO2-Eq', approx: true }
    ])
    // A bound with a share is a cut nobody can check: refused.
    const cut = fits({ fit: 'wider', value: 0.22, share: 0.8 })
    expect(cut.studies[0].counted).toBe(false)
    expect(cut.studies[0].verdict).toContain('a bound keeps its whole figure')
  })

  it('leaves a side open that only bounds from the other side give', () => {
    expect(fits({ fit: 'wider', value: 0.22 }, { fit: 'wider', value: 0.13 }).ranges).toEqual([
      { basis: 'l', low: null, high: 0.22, n: 2, unit: 'kg CO2-Eq', approx: true }
    ])
    expect(fits({ fit: 'narrower', value: 0.09 }).ranges).toEqual([
      { basis: 'l', low: 0.09, high: null, n: 1, unit: 'kg CO2-Eq', approx: true }
    ])
  })

  it('spans every figure when a bound disagrees with the others, instead of leaving it outside', () => {
    expect(fits({ fit: 'narrower', value: 0.3 }, { fit: 'wider', value: 0.2 }).ranges).toEqual([
      { basis: 'l', low: 0.2, high: 0.3, n: 2, unit: 'kg CO2-Eq', approx: true }
    ])
    // A lower bound above the matching study: at least 2.5 says nothing between 1 and 2.5 is too high.
    expect(fits({ fit: 'matches', value: 1 }, { fit: 'narrower', value: 2.5 }).ranges).toEqual([
      { basis: 'l', low: 1, high: 2.5, n: 2, unit: 'kg CO2-Eq', approx: true }
    ])
  })

  it('leaves out one of three studies that lies more than ten times from the others, listed with its reason', () => {
    // Bar soap as the research found it: one study counts the oil as a burden-free by-product.
    const soap = fits(
      { fit: 'matches', value: 0.0772 },
      { fit: 'matches', value: 1.38 },
      { fit: 'narrower', value: 2.58 }
    )
    expect(soap.studies.map((s) => s.counted)).toEqual([false, true, true])
    expect(soap.studies[0].verdict).toBe(
      'Not counted: an outlier, more than ten times from the median of the other studies ' +
        '(0.0772 against 1.98 kg CO2-Eq per l).'
    )
    expect(soap.ranges).toEqual([
      { basis: 'l', low: 1.38, high: 2.58, n: 2, unit: 'kg CO2-Eq', approx: true }
    ])
    // Two studies have no median of others to lie from; within ten times, a study counts.
    expect(fits({ fit: 'matches', value: 0.05 }, { fit: 'matches', value: 1 }).ranges[0]).toMatchObject({
      low: 0.05,
      n: 2
    })
    const near = fits(
      { fit: 'matches', value: 0.15 },
      { fit: 'matches', value: 1 },
      { fit: 'matches', value: 1.4 }
    )
    expect(near.studies.every((s) => s.counted)).toBe(true)
    // A study's own range that reaches within ten times keeps it.
    const reach = fits(
      { fit: 'matches', value: 0.05, high: 0.2 },
      { fit: 'matches', value: 1 },
      { fit: 'matches', value: 1.4 }
    )
    expect(reach.studies.every((s) => s.counted)).toBe(true)
  })

  it('takes outliers out one at a time, the farthest first, and keeps at least two', () => {
    const five = fits(
      { fit: 'matches', value: 0.001 },
      { fit: 'matches', value: 0.9 },
      { fit: 'matches', value: 1 },
      { fit: 'matches', value: 1.2 },
      { fit: 'wider', value: 50 }
    )
    expect(five.studies.map((s) => s.counted)).toEqual([false, true, true, true, false])
    expect(five.ranges).toEqual([{ basis: 'l', low: 0.9, high: 1.2, n: 3, unit: 'kg CO2-Eq', approx: false }])
    // Three studies spread wide: the farthest goes, and two are no longer enough to judge the next.
    const spread = fits(
      { fit: 'matches', value: 0.1 },
      { fit: 'matches', value: 1 },
      { fit: 'matches', value: 100 }
    )
    expect(spread.studies.map((s) => s.counted)).toEqual([false, true, true])
    expect(spread.ranges[0]).toMatchObject({ low: 1, high: 100, n: 2 })
  })

  it('judges figures below zero by their size and never compares figures of both signs', () => {
    const credits = fits(
      { fit: 'matches', value: -0.01 },
      { fit: 'matches', value: -1 },
      { fit: 'matches', value: -1.2 }
    )
    expect(credits.studies.map((s) => s.counted)).toEqual([false, true, true])
    expect(credits.studies[0].verdict).toContain('(-0.01 against -1.1 kg CO2-Eq per l)')
    expect(credits.ranges[0]).toMatchObject({ low: -1.2, high: -1, n: 2 })
    const both = fits(
      { fit: 'matches', value: -0.05 },
      { fit: 'matches', value: 1 },
      { fit: 'matches', value: 1.2 }
    )
    expect(both.studies.every((s) => s.counted)).toBe(true)
  })

  it('counts a delivered study, converts it per basis and builds the range from the counted ones', () => {
    const b = book(
      'https://link.example.org/article/10.1007/s11367-015-0949-2',
      'https://agency.example.eu/report.pdf'
    )
    const out = judgeAnswer(
      {
        studies: [
          study(),
          study({
            citation: 'Agency (2021) Footprint of hair care',
            url: 'https://agency.example.eu/report.pdf',
            doi: '',
            year: 2021,
            unit: 'g CO2-eq',
            value: 3900,
            value_high: 5100,
            boundary_share: 0.9,
            to_basis: [{ basis: 'l', factor: 0.001, how: 'g → kg' }]
          })
        ],
        paragraph:
          'Two studies of rinse-off hair care [1], [2]. See https://agency.example.eu/report.pdf for details.'
      },
      ['l'],
      'kg CO2-Eq',
      b,
      []
    )
    expect(out.studies.map((s) => s.counted)).toEqual([true, true])
    expect(out.studies[1].per_basis[0].low).toBeCloseTo(3.51)
    expect(out.studies[1].per_basis[0].high).toBeCloseTo(4.59)
    expect(out.ranges).toEqual([
      { basis: 'l', low: expect.closeTo(3.51), high: 4.8, n: 2, unit: 'kg CO2-Eq', approx: false }
    ])
    expect(out.paragraph).not.toContain('http')
    expect(out.paragraph.length).toBeLessThanOrEqual(500)
  })

  it('counts a study by its DOI only when a delivered page’s address holds it, and opens it at the resolver', () => {
    const cited = ['https://www.example-journal.org/doi/full/10.1016/J.JCLEPRO.2020.1234']
    const out = judgeAnswer(
      { studies: [study({ url: 'https://memory.example/paper', doi: 'doi:10.1016/j.jclepro.2020.1234' })] },
      ['l'],
      'kg CO2-Eq',
      book(),
      cited
    )
    expect(out.studies[0].counted).toBe(true)
    expect(out.studies[0].address).toBe('https://doi.org/10.1016/j.jclepro.2020.1234')
    // The same study without a delivered page: written from memory, it does not count.
    const none = judgeAnswer(
      { studies: [study({ url: 'https://memory.example/paper' })] },
      ['l'],
      'u',
      book(),
      []
    )
    expect(none.studies[0].counted).toBe(false)
    expect(none.studies[0].verdict).toContain('not among the pages the search delivered')
    expect(none.ranges).toEqual([])
    // A DOI the delivered one only begins with is another paper; a page that goes on after the DOI holds it whole.
    const doiOf = (doi: string, pages: string[]): boolean =>
      judgeAnswer({ studies: [study({ url: '', doi })] }, ['l'], 'u', book(), pages).studies[0].counted
    expect(doiOf('10.1016/j.jclepro.2020.123', cited)).toBe(false)
    expect(
      doiOf('10.1007/s11367-015-0949-2', ['https://link.example.org/10.1007/s11367-015-0949-2/fulltext'])
    ).toBe(true)
    expect(doiOf('10.1016/j.jclepro.2020.1234', ['https://bad.example/%E0%A4%A', ...cited])).toBe(true)
  })

  it('counts a provider’s link only as the page it was resolved to', () => {
    const redirect = 'https://vertexaisearch.cloud.google.com/grounding-api-redirect/AbC123'
    const resolved = new CitationBook()
    resolved.add([{ url: 'https://www.mdpi.com/2071-1050/13/15/8478', via: [redirect] }])
    const at = (b: CitationBook) =>
      judgeAnswer({ studies: [study({ url: redirect, doi: '' })] }, ['l'], 'u', b, []).studies[0]
    expect(at(resolved)).toMatchObject({
      counted: true,
      address: 'https://www.mdpi.com/2071-1050/13/15/8478'
    })
    // The transport keeps a link it could not resolve: it leads nowhere a person could check.
    expect(at(book(redirect)).counted).toBe(false)
  })

  it('a conversion to a count in M is no conversion to metres, and the other way round', () => {
    const url = 'https://link.example.org/article/10.1007/s11367-015-0949-2'
    const perBasis = (to_basis: unknown[]): unknown =>
      judgeAnswer(
        { studies: [study({ to_basis })] },
        ['m', 'M'],
        'u',
        book(url),
        []
      ).studies[0].per_basis.map((b) => [b.basis, b.low])
    const both = [
      { basis: 'M', factor: 0.5, how: 'per month' },
      { basis: 'm', factor: 2, how: 'per metre' }
    ]
    expect(perBasis(both)).toEqual([
      ['m', 9.6],
      ['M', 2.4]
    ])
    expect(perBasis([{ basis: 'm', factor: 2, how: 'per metre' }])).toEqual([['m', 9.6]])
  })

  it('refuses what a person could not check: no conversion, no share, two signs, no value, not comparable', () => {
    const url = 'https://link.example.org/article/10.1007/s11367-015-0949-2'
    const judged = (extra: Record<string, unknown>): string =>
      judgeAnswer({ studies: [study(extra)] }, ['l'], 'u', book(url), []).studies[0].verdict
    expect(judged({ to_basis: [{ basis: 'kg', factor: 1, how: '' }] })).toContain('no conversion')
    expect(judged({ boundary_share: 1.4 })).toContain('boundary share')
    expect(judged({ boundary_share: null })).toContain('boundary share')
    expect(judged({ value: -1, value_high: 2 })).toContain('two signs')
    expect(judged({ value: 0 })).toContain('no number other than zero')
    expect(judged({ comparable: false, why: 'dry shampoo' })).toBe(
      'Not counted: not comparable (dry shampoo).'
    )
    expect(judged({ to_basis: [{ basis: 'l', factor: -2, how: '' }] })).toContain('no conversion')
  })

  it('counts one study once, by DOI, page or first author and year, but never two undated ones by author alone', () => {
    const a = 'https://link.example.org/article/10.1007/s11367-015-0949-2'
    const b = 'https://mirror.example.net/golsteijn.pdf'
    const twice = judgeAnswer({ studies: [study(), study({ url: b })] }, ['l'], 'u', book(a, b), [])
    expect(twice.studies.map((s) => s.counted)).toEqual([true, false])
    expect(twice.ranges[0].n).toBe(1)
    const undated = judgeAnswer(
      {
        studies: [
          study({ doi: '', year: null, url: a, citation: 'Smith, Life cycle of soap' }),
          study({ doi: '', year: null, url: b, citation: 'Smith, Life cycle of shower gel' })
        ]
      },
      ['l'],
      'u',
      book(a, b),
      []
    )
    expect(undated.studies.map((s) => s.counted)).toEqual([true, true])
  })

  it('reads the DOI out of whatever was written around it', () => {
    expect(bareDoi('https://doi.org/10.1007/S11367-015-0949-2.')).toBe('10.1007/s11367-015-0949-2')
    expect(bareDoi('no doi here')).toBe('')
  })

  it('fails an answer without its list of studies, so the range before it stays', () => {
    for (const answer of ['Sorry, nothing found.', null, {}, [{ citation: 'A study' }], { studies: 'none' }])
      expect(() => judgeAnswer(answer, ['l'], 'u', book(), [])).toThrow('without its list of studies')
    expect(judgeAnswer({ studies: [], none: 'Nothing published.' }, ['l'], 'u', book(), [])).toEqual({
      studies: [],
      ranges: [],
      paragraph: '',
      none: 'Nothing published.'
    })
  })
})

describe('the research question', () => {
  it('names the family as the backend describes it, line by line, and nothing else', () => {
    const q = researchQuestion({
      product_kind: 'shampoo',
      sizes: ['250 ml', '500 ml'],
      bases: ['l'],
      indicator: 'climate change',
      unit: 'kg CO2-Eq',
      boundary: 'cradle-to-gate',
      stages: [],
      country: 'DE'
    })
    expect(q.split('\n')).toEqual([
      'Product kind: shampoo',
      'Sizes in this family: 250 ml, 500 ml',
      'Figures needed per: l',
      'Indicator: climate change, in kg CO2-Eq',
      'System boundary: cradle-to-gate',
      'Life-cycle stages: not set',
      'Country of sale: DE'
    ])
  })
})
