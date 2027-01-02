import { describe, expect, it } from 'vitest'

import { factorTo, moveOf, movesOf } from './assumedRange'
import type { Assumption } from './runRecords'
import { fakeBackend, Refusal } from './test/fakeBackend'

/** What the plausible range of an assumed value moves: calculated at its bounds, and unknown where it cannot be. */

const assumed = (id: string, name: string, body: Record<string, unknown>): Assumption => ({
  id,
  attempt_id: 'a-1',
  target: { kind: 'parameter', database: 'Shampoo', name },
  statement: id,
  body,
  state: 'rendered'
})
const at = (scores: number[], extra = {}): { param: string; scores: number[]; breaks?: unknown[] } => ({
  param: 'p',
  scores,
  ...extra
})

describe('the unit an assumption is stated in', () => {
  it('is brought to the parameter’s by what the two units say', () => {
    expect(factorTo(0.25, 'kg', { value: 0.25, unit: 'kg' })).toBe(1)
    expect(factorTo(0.25, 'g', { value: 0.00025, unit: 'kg' })).toBeCloseTo(1e-3)
    expect(factorTo(980, 'g/l', { value: 0.98, unit: 'kg/l' })).toBeCloseTo(1e-3)
    expect(factorTo(3.6, 'MJ/kg', { value: 1, unit: 'kWh/kg' })).toBeCloseTo(1 / 3.6)
    expect(factorTo(10, '%', { value: 0.1 })).toBeCloseTo(1e-2)
    expect(factorTo(0.1, 'kg/kg', { value: 0.1, unit: '-' })).toBe(1)
    expect(factorTo(980, 'gram/litre', { value: 0.98, unit: 'kg/l' })).toBeCloseTo(1e-3)
    expect(factorTo(0.02, 'kg/piece', { value: 0.02, unit: 'kg' })).toBe(1)
  })

  it('has no factor where the figures would only fit by chance', () => {
    expect(factorTo(10, 'g', { value: 0.1, unit: 'kg' })).toBeNull()
    expect(factorTo(10, 'kg', { value: 0.1, unit: 'KG' })).toBeNull()
    expect(factorTo(1, 'kg', { value: 1, unit: 'l' })).toBeNull()
    expect(factorTo(0.25, '', { value: 0.00025, unit: 'kg' })).toBeNull()
    expect(factorTo(1, 'kg/liter', { value: 1, unit: 'kg' })).toBeNull()
    expect(factorTo(1, 'mWh', { value: 1000, unit: 'kWh' })).toBeNull()
    expect(factorTo(0.9, '', { value: 0.1 })).toBeNull()
  })

  it('leaves a zero a zero', () => {
    expect(factorTo(0, 'kg', { value: 0, unit: 'kg' })).toBe(1)
    expect(factorTo(5, 'kg', { value: 0, unit: 'kg' })).toBeNull()
  })
})

describe('the move of a range', () => {
  it('is the larger side, relative to the result the model has', () => {
    expect(moveOf(2, at([1.9, 2.3]))).toBeCloseTo(0.15)
    expect(moveOf(-2, at([-1, -2]))).toBeCloseTo(0.5)
  })

  it('is unknown when a bound breaks another parameter’s rule, a score is missing or the result is zero', () => {
    expect(moveOf(2, at([1.9, 2.3], { breaks: [{ at: 1 }] }))).toBeNull()
    expect(moveOf(2, at([1.9, NaN]))).toBeNull()
    expect(moveOf(0, at([1, 2]))).toBeNull()
    expect(moveOf(undefined, undefined)).toBeNull()
  })

  const range = { value: 0.25, low: 0.2, high: 0.3, unit: 'g' }
  const held = new Map([
    ['tablet', { value: 0.00025, unit: 'kg' }],
    ['other', { value: 7 }],
    ['refused', { value: 0.25 }]
  ])

  it('is asked for in the parameter’s unit, in one run for all, only where value, range and parameter fit', async () => {
    const { api, seen } = fakeBackend({
      'POST /api/v1/calc/sensitivity/ranges': () => ({
        score: 2,
        ranges: [
          { param: 'refused', error: 'Not allowed.' },
          { param: 'tablet', scores: [1.8, 2.1] }
        ]
      })
    })
    const standing = [
      assumed('A-5', 'refused', { ...range, unit: undefined }),
      assumed('A-1', 'tablet', range),
      assumed('A-2', 'tablet', { value: 0.25 }),
      assumed('A-3', 'other', range),
      assumed('A-4', 'gone', range),
      { ...assumed('A-6', '', range), target: { kind: 'process' as const, database: 'Shampoo', code: 'p' } }
    ]
    const moves = await movesOf(api, 'Shampoo', 'sold', ['GWP'], standing, held)
    expect([...moves]).toEqual([['A-1', expect.closeTo(0.1)]])
    expect(seen).toHaveLength(1)
    expect(seen[0].body).toMatchObject({
      database: 'Shampoo',
      code: 'sold',
      method: ['GWP'],
      ranges: [{ param: 'refused' }, { param: 'tablet' }]
    })
    const values = (seen[0].body as { ranges: Array<{ values: number[] }> }).ranges[1].values
    expect(values[0]).toBeCloseTo(0.0002)
    expect(values[1]).toBeCloseTo(0.0003)
  })

  it('asks nothing when no range fits, and stays unknown when the run fails', async () => {
    const { api, seen } = fakeBackend({
      'POST /api/v1/calc/sensitivity/ranges': () => {
        throw new Refusal(400, 'No system.', 'lca')
      }
    })
    expect((await movesOf(api, 'Shampoo', 'sold', ['GWP'], [assumed('A-4', 'gone', range)], held)).size).toBe(
      0
    )
    expect(seen).toHaveLength(0)
    expect(
      (await movesOf(api, 'Shampoo', 'sold', ['GWP'], [assumed('A-1', 'tablet', range)], held)).size
    ).toBe(0)
  })
})
