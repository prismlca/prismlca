import { describe, expect, it } from 'vitest'
import { hotspotsSection } from './reviewHotspots'

const DB = 'Shelf'
const code = (n: number): string => String(n).padStart(32, '0')

/** A background dataset as the contribution tree carries it, reached by the exchange `x`. */
const bg = (n: string, imp: number, x?: string, ch?: unknown[]) => ({
  db: 'ecoinvent',
  c: code(n.length),
  n,
  g: 'GLO',
  a: imp * 2,
  u: 'kilogram',
  imp,
  dir: 0,
  shr: imp / 10,
  isic: '',
  cpc: '',
  ...(x ? { x } : {}),
  ...(ch ? { ch } : {})
})
const own = (n: string, imp: number, ch: unknown[]) => ({ ...bg(n, imp, undefined, ch), db: DB, g: 'DE' })

const result = (ch: unknown[], inputs: Record<string, number> = {}, more: Record<string, unknown> = {}) => ({
  meta: { method: ['IPCC 2021', 'GWP100'], total: 10, unit: 'kg CO2-Eq', inputs, ...more },
  lookups: { isic: { '4711': 'Retail sale' }, cpc: {} },
  tree: { ...own('shelf', 10, ch), a: 1, u: 'unit' }
})

const lines = (text: string, from: string): string[] => {
  const all = text.split('\n')
  const at = all.findIndex((l) => l.startsWith(from))
  return all.slice(at + 1)
}

describe('the hotspots of the review dossier', () => {
  it('puts the biggest input first, whatever the order they were entered in', () => {
    const { text, gaps } = hotspotsSection(
      result([own('assembly', 9.5, [bg('screws', 0.5, 'u1'), bg('board', 9, 'u2', [bg('glue', 4)])])]),
      DB,
      []
    )
    expect(gaps).toEqual([])
    expect(lines(text, 'INPUTS OF THIS MODEL').slice(0, 2)).toEqual([
      '- 90.0 % | 9 | 18 kilogram | board [GLO] | in: assembly',
      '- 5.0 % | 0.5 | 1 kilogram | screws [GLO] | in: assembly'
    ])
    expect(lines(text, 'WHERE IT ARISES').slice(0, 5)).toEqual([
      '100.0 % | 1 unit | * shelf [DE]',
      ' 95.0 % | 19 kilogram | * assembly [DE]',
      '  90.0 % | 18 kilogram | board [GLO]',
      '   40.0 % | 8 kilogram | glue [GLO]',
      '  5.0 % | 1 kilogram | screws [GLO]'
    ])
  })

  it('carries no codes, uids or classification tables', () => {
    const { text } = hotspotsSection(result([bg('board', 9, 'uid-of-the-board')]), DB, [])
    expect(text).not.toMatch(/0{20}|uid-of|Retail/)
  })

  it('counts an input used on several branches once, with its exact impact', () => {
    // Two visits above the cutoff and one below it, which the tree does not show.
    const twice = [own('a', 2, [bg('diesel', 2, 'u1')]), own('b', 1, [bg('diesel', 1, 'u1')])]
    const { text } = hotspotsSection(result(twice, { u1: 3.05 }), DB, [])
    expect(text.match(/^- .*diesel.*/gm)).toEqual(['- 30.5 % | 3.05 | 6.1 kilogram | diesel [GLO] | in: a'])
  })

  it('names a big input the tree does not reach, and sums up the small ones', () => {
    const acts = [
      {
        name: 'end of life',
        exchanges: [
          { uid: 'credit', input: { name: 'heat, avoided', location: 'DE' } },
          { uid: 'small', input: { name: 'label', location: 'DE' } }
        ]
      }
    ]
    const { text } = hotspotsSection(
      result([bg('board', 12, 'u1')], { u1: 12, credit: -2, small: 0.05, other: -0.02 }),
      DB,
      acts
    )
    expect(lines(text, 'INPUTS OF THIS MODEL')[1]).toBe(
      '- -20.0 % | -2 | amount: see the process list | heat, avoided [DE] | in: end of life'
    )
    expect(text).toContain('Not listed: 2 more such inputs, together 0.3 % of the result, the biggest 0.5 %.')
    expect(text).not.toContain('label')
  })

  it('gives up the smallest shares when it is long, never the end, and says up to which size', () => {
    // The biggest input is the last one entered.
    const many = Array.from({ length: 400 }, (_, i) =>
      bg(`dataset ${i} ${'with a long name '.repeat(5)}`, 0.1 + i / 1000, `u${i}`)
    )
    const { text, gaps } = hotspotsSection(result(many), DB, [])
    expect(text.length).toBeLessThanOrEqual(25_000)
    expect(lines(text, 'INPUTS OF THIS MODEL')[0]).toContain('dataset 399 ')
    expect(gaps).toHaveLength(2)
    for (const [i, line] of [/^- .*dataset (\d+) /gm, /^ .*dataset (\d+) /gm].entries()) {
      const bar = Number(/each at most ([\d.]+) % of the result/.exec(gaps[i])?.[1])
      const shown = [...text.matchAll(line)].map((m) => Number(m[1]))
      const smallest = Math.min(...shown)
      // The next smaller one was dropped, so it may not exceed the bar the text names.
      expect((0.1 + (smallest - 1) / 1000) * 10).toBeLessThanOrEqual(bar)
      expect(gaps[i]).not.toContain(';')
    }
  })

  it('keeps a small branch when something big hangs under it', () => {
    // A burden and its credit cancel in the parent, which alone would be among the first to go.
    const hidden = own('recycling', 0.01, [bg('sorting', 5, 'big'), bg('credit', -4.99, 'minus')])
    const many = Array.from({ length: 400 }, (_, i) => bg(`${i} ${'long name '.repeat(9)}`, 0.2, `u${i}`))
    const tree = lines(hotspotsSection(result([hidden, ...many]), DB, []).text, 'WHERE IT ARISES')
    expect(tree.slice(1, 4).map((l) => l.replace(/ \|.*\| /, ' '))).toEqual([
      ' 0.1 % * recycling [DE]',
      '  50.0 % sorting [GLO]',
      '  -49.9 % credit [GLO]'
    ])
  })

  it('says that absence is not a gap of the model, and claims no size for what is not listed', () => {
    const { text } = hotspotsSection(result([bg('board', 9, 'u1')]), DB, [])
    expect(text).toContain('does not show that it is missing')
    expect(text).not.toMatch(/BELOW the cutoff/)
  })

  it('keeps as many as fit when all are the same size, and never calls them too small to list', () => {
    const same = Array.from({ length: 100 }, (_, i) => bg(`${i} ${'long name '.repeat(20)}`, 0.1, `u${i}`))
    const { text, gaps } = hotspotsSection(result(same), DB, [])
    expect(text.match(/^- 1\.0 %/gm)?.length).toBeGreaterThan(40)
    expect(gaps[0]).toMatch(/of 100 inputs left out for length, each at most 1\.0 % of the result/)
    expect(text).not.toContain('none reaches')
  })

  it('shows what cancels out when the total is zero', () => {
    const both = [bg('burden', 10, 'u1'), bg('credit', -10, 'u2')]
    const { text } = hotspotsSection(result(both, {}, { total: 0 }), DB, [])
    expect(text).toContain('shares are given of the biggest single contribution, 10 kg CO2-Eq')
    expect(lines(text, 'INPUTS OF THIS MODEL').slice(0, 2)).toEqual([
      '- 100.0 % | 10 | 20 kilogram | burden [GLO] | in: shelf',
      '- -100.0 % | -10 | -20 kilogram | credit [GLO] | in: shelf'
    ])
  })

  it('has nothing to say without a tree, and says so when nothing contributes', () => {
    const none = { ...result([], {}, { total: 0 }), tree: { ...bg('shelf', 0), db: DB } }
    expect(hotspotsSection(none, DB, []).text).toMatch(/Nothing in the model contributes/)
    expect(hotspotsSection({}, DB, [])).toEqual({ text: '', gaps: [] })
  })
})
