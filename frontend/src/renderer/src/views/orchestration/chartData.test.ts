import { describe, expect, it } from 'vitest'

import type { ChartItem } from './assortmentApi'
import { depthOf, fits, inkOn, leaves, makeUp, ringed, shapes, type TreeShape } from './assortmentTree'
import type { ResultPoint, ResultsChartData } from './reviewApi'
import { basesOf, needsLog, PIECE, spreadRows } from './spreadPoints'

const product = (id: string, footprint: number): ChartItem => ({
  id,
  name: id,
  kind: 'product',
  footprint,
  model: null,
  chat_id: null,
  state: 'accepted'
})
const branch = (id: string, ...children: ChartItem[]): ChartItem => ({
  id,
  name: id,
  kind: 'category',
  footprint: children.reduce((n, c) => n + c.footprint, 0),
  children
})

describe('the tree of the assortment chart', () => {
  const tree = [
    branch('paper', branch('rolls', branch('roll', product('a', 6), product('b', 2)))),
    branch('soap', product('c', 3), product('credit', -1))
  ]

  it('folds a chain of single nodes and leaves a credit out of what it draws', () => {
    const [paper, soap] = shapes(tree, new Map())
    expect(paper.name).toBe('paper')
    expect(paper.children?.map((c) => [c.name, c.value, c.opens])).toEqual([
      ['a', 6, 'paper'],
      ['b', 2, 'paper']
    ])
    expect([soap.value, soap.children?.length]).toEqual([3, 1])
    expect(shapes([branch('x', product('only', -2))], new Map())).toEqual([])
  })

  it('keeps the colour of a branch when the order changes', () => {
    const colors = new Map<string, string>()
    const before = shapes(tree, colors).map((s) => s.itemStyle.color)
    expect(shapes([...tree].reverse(), colors).map((s) => s.itemStyle.color)).toEqual([...before].reverse())
    expect([inkOn('#2f4e66'), inkOn('#ffffff'), inkOn('rgb(47, 78, 102)')]).toEqual([
      '#ffffff',
      '#17240a',
      '#ffffff'
    ])
  })

  it('puts every product in the outermost ring', () => {
    const uneven = shapes(
      [branch('x', branch('y', product('a', 1), product('b', 1)), product('c', 1))],
      new Map()
    )
    const ends = (s: TreeShape, at = 1): number[] =>
      s.children ? s.children.flatMap((c) => ends(c, at + 1)) : [at]
    expect(depthOf(uneven)).toBe(3)
    expect(ringed(uneven).flatMap((s) => ends(s))).toEqual([3, 3, 3])
  })

  it('writes a name only where it fits', () => {
    expect(fits('Night cream\n5 %', 60, 45, 6, 15)).toBe(true) // three lines
    expect(fits('Night cream\n5 %', 60, 44, 6, 15)).toBe(false)
    expect(fits('Night cream\n5 %', 66, 30, 6, 15)).toBe(true) // the name on one line
    expect(fits('Waschmittel', 60, 90, 6, 15)).toBe(false) // one word wider than the area
  })

  it('counts the largest products that make up most of the sum, where that means something', () => {
    expect(leaves(tree).map((l) => l.id)).toEqual(['a', 'c', 'b', 'credit'])
    expect(makeUp(leaves([tree[0]]), 0.8)).toBe(2)
    expect(makeUp(leaves([tree[0]]), 0.75)).toBe(1)
    expect(makeUp(leaves(tree), 0.8)).toBeNull()
    expect(makeUp([], 0.8)).toBeNull()
  })
})

describe('the rows of the spread per family', () => {
  const point = (
    name: string,
    family: string | null,
    score: number,
    per?: [number, string]
  ): ResultPoint => ({
    product_id: name,
    name,
    family,
    state: 'accepted',
    light: null,
    model: null,
    chat_id: null,
    score,
    per_quantity: per ? { value: per[0], basis: per[1] } : null
  })
  const data = {
    points: [
      point('1', 'Soap', 1, [2, 'kg']),
      point('2', null, 5),
      point('3', 'Balm', 3, [6, 'Wl']),
      point('4', 'Balm', 1, [2, 'WL']),
      point('5', 'Balm', 2)
    ],
    ranges: [{ family: 'Balm', basis: 'wl', low: 1, high: null, studies: 2 }]
  } as unknown as ResultsChartData

  it('go by name, with the median and, per quantity, the literature range', () => {
    expect(basesOf(data.points)).toEqual([PIECE, 'Wl', 'kg'])
    const piece = spreadRows(data, PIECE)
    expect(piece.map((r) => [r.family, r.points.length, r.median])).toEqual([
      ['Balm', 3, 2],
      ['Soap', 1, 1],
      [null, 1, 5]
    ])
    expect(piece[0].range).toBeNull() // a range is per kg, l or counted unit, never per piece as built
    const [balm] = spreadRows(data, 'Wl')
    expect([balm.points.length, balm.median, balm.range?.low]).toEqual([2, 4, 1])
  })

  it('go on a logarithmic axis only where they are far apart and above zero', () => {
    const rows = (...v: number[]) =>
      spreadRows({ ...data, points: v.map((x, i) => point(`${i}`, 'F', x)) }, PIECE)
    expect([needsLog(rows(1, 40)), needsLog(rows(1, 20)), needsLog(rows(-1, 40)), needsLog([])]).toEqual([
      true,
      false,
      false,
      false
    ])
  })

  it('keep metres apart from a count in M', () => {
    const points = [point('1', 'Tape', 1, [1, 'm']), point('2', 'Tape', 1, [9, 'M'])]
    expect(basesOf(points)).toEqual([PIECE, 'm', 'M'])
    expect(spreadRows({ ...data, points }, 'm')[0].median).toBe(1)
  })

  it('stay on a linear axis beside a literature range below zero', () => {
    const points = [point('1', 'F', 1, [1, 'kg']), point('2', 'F', 1, [100, 'kg'])]
    const ranges = [{ family: 'F', basis: 'kg', low: -10, high: -5, studies: 2 }]
    expect(needsLog(spreadRows({ ...data, points }, 'kg'))).toBe(true)
    expect(needsLog(spreadRows({ ...data, points, ranges }, 'kg'))).toBe(false)
  })
})
