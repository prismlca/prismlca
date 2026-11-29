import { describe, expect, it } from 'vitest'
import { estimateRevision, revisionCost } from './estimate'

/** The estimate "Revise…" shows before it runs: priced from the prompts that will be sent. */
const PRICE = { input: 1, output: 10 } // $ per million tokens

describe('the arithmetic', () => {
  it('prices one answer and one reading, then the usual round after them', () => {
    const cost = revisionCost({
      writerPrompt: 35_000, // 10 000 tokens
      readerPrompt: 35_000,
      chapter: 3_500, // 1 000 tokens
      writer: PRICE,
      reader: PRICE
    })
    // writer: 10 000 in, 500 + 800 out; reader: 10 000 in, 1 200 out
    expect(cost.low).toBeCloseTo((10_000 + 13_000 + 10_000 + 12_000) / 1e6, 8)
    expect(cost.typical).toBeGreaterThan(cost.low * 2)
  })

  it('grows with the prompt the writer is sent', () => {
    const small = revisionCost({
      writerPrompt: 10_000,
      readerPrompt: 10_000,
      chapter: 2_000,
      writer: PRICE,
      reader: PRICE
    })
    const large = revisionCost({
      writerPrompt: 90_000,
      readerPrompt: 10_000,
      chapter: 2_000,
      writer: PRICE,
      reader: PRICE
    })
    expect(large.low).toBeGreaterThan(small.low)
  })
})

describe('the estimate', () => {
  const brief = {
    title: 'Interpretation',
    prompt: 'Interpret the results.',
    snapshot_id: 'snap',
    update: {
      text: 'Packaging leads.',
      printed: 'Packaging leads.',
      changes: [],
      open_points: [],
      lookups: []
    }
  }
  const base = {
    brief,
    writer: 'w',
    reader: 'r',
    lookups: false,
    literature: false,
    reviewPath: '/r/sections/s1/review-brief',
    label: (id: string) => ({ w: 'Writer Model', r: 'Reader Model' })[id] ?? id,
    ceiling: 15
  }

  it('sizes the reader from its own brief and names both models', async () => {
    const asked: string[] = []
    const out = await estimateRevision({
      ...base,
      api: async (_m, path) => {
        asked.push(path)
        return { title: 'Interpretation', printed: 'Packaging leads.', facts: { big: 'x'.repeat(50_000) } }
      },
      prices: async () => ({ w: PRICE, r: PRICE })
    })
    expect(asked).toEqual(['/r/sections/s1/review-brief'])
    expect(out).toMatchObject({ writer: 'Writer Model', reader: 'Reader Model', unpriced: [], ceiling: 15 })
    expect(out.cost?.low).toBeGreaterThan(0)
  })

  it('names a model without a price instead of guessing one', async () => {
    const out = await estimateRevision({
      ...base,
      api: async () => {
        throw new Error('backend down')
      },
      prices: async () => ({ w: PRICE })
    })
    expect(out.cost).toBeNull()
    expect(out.unpriced).toEqual(['Reader Model'])
  })
})
