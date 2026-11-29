import { describe, expect, it } from 'vitest'
import { tradeFormsKeptWhole, type SplitCandidate } from './recipeSubstances'

const form = (id: string, share: number, parts: string[]): SplitCandidate<string> => ({
  line: id,
  share,
  whole: `${id} (trade form)`,
  parts
})
const plain = (id: string, share: number): SplitCandidate<string> => ({ line: id, share, whole: id })

describe('the trade forms a recipe keeps whole', () => {
  it('keeps none while the split recipe stays within the cap', () => {
    const lines = [plain('water', 0.6), form('A', 0.3, ['a1', 'water']), form('B', 0.1, ['b1', 'b2'])]
    expect(tradeFormsKeptWhole(lines, 4)).toEqual(new Set())
  })

  it('keeps the smallest shares whole until the cap holds', () => {
    // Split: water, a1, a2, b1, b2, c1, c2 — seven. Each whole form takes two and adds one.
    const lines = [
      plain('water', 0.4),
      form('A', 0.3, ['a1', 'a2']),
      form('B', 0.05, ['b1', 'b2']),
      form('C', 0.25, ['c1', 'c2'])
    ]
    expect(tradeFormsKeptWhole(lines, 6)).toEqual(new Set(['B']))
    expect(tradeFormsKeptWhole(lines, 5)).toEqual(new Set(['B', 'C']))
  })

  it('passes over a trade form whose substances the recipe doses anyway: whole, it only adds its name', () => {
    // B is water and a1, both in the recipe without it; keeping it whole would make seven names of six.
    const lines = [
      plain('water', 0.5),
      form('A', 0.3, ['a1', 'a2', 'a3']),
      form('B', 0.05, ['Water', 'A1 ']),
      form('C', 0.15, ['c1', 'c2'])
    ]
    expect(tradeFormsKeptWhole(lines, 5)).toEqual(new Set(['C']))
  })

  it('keeps them whole regardless when no single one lowers the count, so a cap of one per line always holds', () => {
    // Both forms are the same three substances: either one whole only adds its name; both whole make two.
    const lines = [form('A', 0.6, ['a', 'b', 'c']), form('B', 0.4, ['c', 'b', 'a'])]
    expect(tradeFormsKeptWhole(lines, 2)).toEqual(new Set(['A', 'B']))
  })
})
