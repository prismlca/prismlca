/**
 * The range at a run's review: when the second pass is due, what it reads, and what the worker gets beside its
 * finding. The model's result and the backend's range are stood in for.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import type { Transport } from './coreCalls'
import type { TaskRange } from './referenceRecords'
import { CitationBook } from '../ai/citationBook'
import { judgeAnswer, type JudgedStudy } from './referenceStudies'

const candidates = vi.fn()
const compute = vi.fn()
vi.mock('./coreCalls', () => ({
  referenceCandidates: (...a: unknown[]) => candidates(...a),
  computeMethods: (...a: unknown[]) => compute(...a)
}))
const taskRange = vi.fn()
vi.mock('./referenceRecords', () => ({ references: { taskRange: (...a: unknown[]) => taskRange(...a) } }))

const { rangeCheck, rangeDossier, workerAttachment, worthALook, whereItLies, RANGE_CHECK_SYSTEM } =
  await import('./reviewReference')

const study = (citation: string, address: string, year = 2021): JudgedStudy =>
  ({ citation, year, functional_unit: '1 kg of product', boundary: 'cradle-to-gate', address }) as JudgedStudy
const studies = [
  study('Kroehnert & Stucki 2021, Sustainability 13(15) 8478', 'https://doi.org/10.3390/su13158478'),
  study('EPD liquid shampoo', 'https://example.org/epd', 2023)
]
const ranged = (built: number, over: Partial<TaskRange> = {}): TaskRange =>
  ({
    range: { basis: 'l', low: 1, high: 4.7, n: 2, unit: 'kg CO2-Eq', approx: false },
    studies,
    paragraph: 'Two studies of liquid shampoo [1], [2].',
    built,
    factor: built > 4.7 ? built / 4.7 : 1 / built,
    other_sign: false,
    above: built > 4.7,
    ...over
  }) as TaskRange

const LEAD = ['IPCC 2021', 'climate change', 'GWP100']
const api = {} as Transport

beforeEach(() => {
  candidates.mockReset().mockResolvedValue([{ code: 'root', is_root: true, unit: 'unit' }])
  compute.mockReset().mockResolvedValue({ results: [{ score: 4.31, unit: 'kg CO2-Eq' }] })
  taskRange.mockReset()
})

describe('the range at review', () => {
  it('looks a second time only when the result lies more than a factor of two outside, or has the other sign', () => {
    expect(worthALook(ranged(9.3))).toBe(false)
    expect(worthALook(ranged(9.5))).toBe(true)
    expect(worthALook(ranged(0.4))).toBe(true)
    expect(worthALook(ranged(-1, { factor: null, other_sign: true }))).toBe(true)
  })

  it('measures the lead result of the one reference product, per piece', async () => {
    taskRange.mockResolvedValue(ranged(14.4))
    const check = await rangeCheck(api, 'task-1', LEAD, true)('db-1')
    expect(taskRange).toHaveBeenCalledWith(api, 'task-1', {
      method: LEAD,
      score: 4.31,
      amount: 1,
      unit: 'unit',
      resultUnit: 'kg CO2-Eq'
    })
    expect(check?.system).toBe(RANGE_CHECK_SYSTEM)
  })

  it('has nothing to say without a lead indicator, a single reference product, a range or a distance', async () => {
    expect(await rangeCheck(api, 't', null, true)('db')).toBeNull()
    candidates.mockResolvedValueOnce([
      { code: 'a', is_root: true },
      { code: 'b', is_root: true }
    ])
    expect(await rangeCheck(api, 't', LEAD, true)('db')).toBeNull()
    taskRange.mockResolvedValueOnce({ range: null, built: 14.4 })
    expect(await rangeCheck(api, 't', LEAD, true)('db')).toBeNull()
    taskRange.mockResolvedValueOnce(ranged(3))
    expect(await rangeCheck(api, 't', LEAD, true)('db')).toBeNull()
  })

  it('shows the second pass the range and the studies, without their addresses', () => {
    const text = rangeDossier(ranged(14.4), 'THE DOSSIER', '[F1] A finding.')
    expect(text).toContain('THE DOSSIER\n\nTHE REVIEW WRITTEN FROM IT:\n[F1] A finding.')
    expect(text).toContain('Per l of product: 1–4.7 kg CO2-Eq, from 2 comparable studies.')
    expect(text).toContain('14.4 kg CO2-Eq per l. It lies a factor of 3.06 above the range.')
    expect(text).toContain('[1] Kroehnert & Stucki 2021, Sustainability 13(15) 8478, per 1 kg of product')
    expect(text).toContain('[2] EPD liquid shampoo (2023)')
    expect(text).not.toContain('https://')
    expect(rangeDossier(ranged(0.4), '', '')).toContain('a factor of 2.5 below the range')
    expect(rangeDossier(ranged(-1, { other_sign: true }), '', '')).toContain(
      'It has the other sign than the range.'
    )
    // A range of upper bounds only: its one end, and why it is a rough bracket.
    const open = rangeDossier(
      ranged(0.9, {
        range: { basis: 'l', low: null, high: 0.22, n: 2, unit: 'kg CO2-Eq', approx: true },
        factor: 0.9 / 0.22,
        above: true
      }),
      '',
      ''
    )
    expect(open).toContain('Per l of product: at most 0.22 kg CO2-Eq, from 2 comparable studies.')
    expect(open).toContain('so it is a rough bracket')
    expect(open).toContain('above the range')
  })

  it('gives the worker the paragraph and the studies to read up on, never the range’s figures', () => {
    const web = workerAttachment(ranged(14.4), true)
    expect(web).toContain('Two studies of liquid shampoo [1], [2].')
    expect(web).toContain('— https://doi.org/10.3390/su13158478')
    expect(web).toContain('open these studies with your web search')
    expect(web).toContain('never change a value to move it toward them')
    expect(web).not.toMatch(/4\.7|14\.4|3\.06/)
    // A study names itself and where to read it; the agent's words on it (unit, boundary) stay with the reviewer.
    expect(web).toContain(
      '[1] Kroehnert & Stucki 2021, Sustainability 13(15) 8478 — https://doi.org/10.3390/su13158478'
    )
    expect(web).not.toMatch(/1 kg of product|cradle-to-gate/)
    expect(workerAttachment(ranged(14.4), false)).toContain('You cannot search the web in this run.')
    // A sentence of the research's paragraph with a figure in it stays out; study numbers and years are no figures.
    const told = workerAttachment(
      ranged(14.4, {
        paragraph:
          'Two studies of liquid shampoo [1], [2]. Both give 1–4.7 kg CO2-Eq per l. [1] is from 2021.'
      }),
      true
    )
    expect(told).toContain('Two studies of liquid shampoo [1], [2]. [1] is from 2021.')
    expect(told).not.toContain('Both give')
  })

  it('numbers each study as the research’s paragraph cites it, so one that did not count leaves a gap', () => {
    // Bar soap: the first study listed is an outlier and does not count; the paragraph speaks of it as [1].
    const urls = [0, 1, 2].map((i) => `https://site${i}.example.org/soap.pdf`)
    const book = new CitationBook()
    book.add(urls.map((url) => ({ url })))
    const judged = judgeAnswer(
      {
        studies: [0.0772, 1.38, 2.58].map((value, i) => ({
          citation: ['Gaurav', 'Natura', 'ICRC'][i] + ` (${2021 + i}) soap`,
          url: urls[i],
          year: 2021 + i,
          value,
          unit: 'kg CO2-eq',
          boundary_share: 1,
          boundary_fit: 'matches',
          to_basis: [{ basis: 'kg', factor: 1, how: 'per kg' }],
          comparable: true
        })),
        paragraph: '[1] counts the oil as a burden-free by-product; [2] and [3] do not.'
      },
      ['kg'],
      'kg CO2-Eq',
      book,
      []
    )
    // What the backend hands on: the counted studies only.
    const counted = ranged(14.4, {
      studies: judged.studies.filter((s) => s.counted),
      paragraph: judged.paragraph
    })
    for (const text of [rangeDossier(counted, 'DOSSIER', 'REVIEW'), workerAttachment(counted, true)]) {
      expect(text).toContain('[1] counts the oil as a burden-free by-product')
      expect(text).toMatch(/\[2\] Natura \(2022\) soap/)
      expect(text).toMatch(/\[3\] ICRC \(2023\) soap/)
      expect(text).not.toMatch(/\[1\] (Natura|ICRC)/)
    }
    // A research stored without the numbers still numbers its studies in order.
    expect(rangeDossier(ranged(14.4), 'D', 'R')).toContain('[2] EPD liquid shampoo (2023)')
  })

  it('tells the builder which way the result lies, never how far', () => {
    expect(rangeCheck).toBeTypeOf('function')
    expect(whereItLies(ranged(14.4))).toBe('the result lies far above what those studies give')
    expect(whereItLies(ranged(0.4))).toBe('the result lies far below what those studies give')
    expect(whereItLies(ranged(-1, { other_sign: true }))).toBe(
      'the result has the other sign than what those studies give'
    )
  })
})
