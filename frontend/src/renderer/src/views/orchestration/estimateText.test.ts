import { describe, expect, it } from 'vitest'

import { costPhrase, estimateSuffix } from './estimateText'

/** A button that costs money says the model and about what it costs, in words a person reads at a glance. */
describe('the estimate on a button', () => {
  it('says one figure or a range, and never a bound: the requests are not capped at it', () => {
    expect(costPhrase({ low: 0.121, high: 0.124 })).toBe('about $0.12')
    expect(costPhrase({ low: 0.004, high: 0.07 })).toBe('about $0.01–$0.07')
    expect(costPhrase({ low: 0.02, high: 0.09 })).toBe('about $0.02–$0.09')
    expect(costPhrase({ low: 1.2, high: 3.4 })).toBe('about $1.2–$3.4')
    expect(costPhrase({ low: 0.001, high: 0.004 })).toBe('about $0.01')
    expect(costPhrase(null)).toBeNull()
  })

  it('names the model alone when its price is not known here', () => {
    expect(estimateSuffix('Claude Sonnet', { low: 0.02, high: 0.09 })).toBe(
      ' · Claude Sonnet · about $0.02–$0.09'
    )
    expect(estimateSuffix('Claude Sonnet', null)).toBe(' · Claude Sonnet')
  })
})
