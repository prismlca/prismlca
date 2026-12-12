/** The followers forecast of the pilot release, narrowed to the families you keep as you choose. */
import { describe, expect, it } from 'vitest'

import type { RunForecast } from '../../../../shared/orchestration'
import { releasedForecast } from './pilotForecast'

const forecast = (families: RunForecast['families'], expectedUsd: number | null): RunForecast => ({
  families,
  expectedUsd,
  worstUsd: families.reduce((n, f) => n + f.followers, 0) * 1.5,
  leftUsd: 20,
  basis: 'As the run forecast it.'
})

describe('the forecast of the families you release', () => {
  const both = forecast(
    [
      { family: 'Shampoo', followers: 3, perFollowerUsd: 1.2 },
      { family: 'Soap', followers: 2, perFollowerUsd: 0.5 }
    ],
    4.6
  )

  it('counts every family while all are released, and only the kept ones after one is left out', () => {
    expect(releasedForecast(both, () => true)).toEqual({
      expectedUsd: 4.6,
      worstUsd: 7.5,
      basis: 'As the run forecast it.'
    })
    const kept = releasedForecast(both, (f) => f !== 'Soap')
    expect(kept.expectedUsd).toBeCloseTo(3.6)
    expect(kept.worstUsd).toBe(4.5)
  })

  it('gives an estimate once the one family without its own is left out, and says where it comes from', () => {
    const unknown = forecast(
      [
        { family: 'Shampoo', followers: 3, perFollowerUsd: 1.2 },
        { family: 'Soap', followers: 2, perFollowerUsd: null }
      ],
      null
    )
    expect(releasedForecast(unknown, () => true)).toEqual({
      expectedUsd: null,
      worstUsd: 7.5,
      basis: 'As the run forecast it.'
    })
    const kept = releasedForecast(unknown, (f) => f !== 'Soap')
    expect(kept.expectedUsd).toBeCloseTo(3.6)
    expect(kept.basis).toBe(
      "From the pilots of the families you release, priced again for the followers' model; each follower at most $1.50."
    )
  })
})
