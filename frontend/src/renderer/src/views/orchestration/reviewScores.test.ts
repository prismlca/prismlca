/** The scores of many products at once: asked for in parts the backend takes, and added up. */
import { describe, expect, it } from 'vitest'

import { installPrism } from '../../test/render'

describe('the scores of more products than one request may name', () => {
  it('asks in parts of at most 500 and merges what comes back', async () => {
    const asked: number[] = []
    installPrism({
      'GET /api/v1/orchestration/portfolios/pf/scores': (_body: unknown, path: string) => {
        const ids = new URLSearchParams(path.split('?')[1]).getAll('ids')
        asked.push(ids.length)
        return {
          scores: Object.fromEntries(
            ids.map((id) => [id, { priority: 1, light: 'green', self_score: null }])
          ),
          methods: [['EF', 'climate change']]
        }
      }
    })
    const { reviewApi } = await import('./reviewApi')
    const ids = Array.from({ length: 1203 }, (_, i) => `p${i}`)
    const out = await reviewApi.scores('pf', ids)
    expect(asked.sort((a, b) => b - a)).toEqual([500, 500, 203])
    expect(Object.keys(out.scores)).toHaveLength(1203)
    expect(out.methods).toEqual([['EF', 'climate change']])
  })
})
