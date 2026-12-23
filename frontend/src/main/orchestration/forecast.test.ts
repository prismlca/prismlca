import { describe, expect, it } from 'vitest'

import type { PilotSummary } from '../../shared/orchestration'
import { forecast, type Priced } from './forecast'

/**
 * What the followers would cost: the pilots' own requests priced again under the followers' model — each in
 * the tier its prompt falls in — the other legs as they were, the mean per family, never above a follower's
 * cap; and only the bound where the followers' model has no price here.
 */
type Req = { model: string; prompt: number; cached: number; completion: number; cost_usd: number }
const pilot = (cost: number, models: string[], main_requests?: Req[]) =>
  ({
    task_id: 't',
    product: 'p',
    state: 'finished',
    cost_usd: cost,
    models,
    main_requests
  }) as PilotSummary['families'][0]['pilots'][0]

const summary = (families: Partial<PilotSummary['families'][0]>[], spent = 4): PilotSummary => ({
  run_id: 'r1',
  phase: 'pilots',
  state: 'interrupted',
  waiting_for_release: true,
  spent_usd: spent,
  families: families.map((f) => ({
    family: 'Shampoo',
    released: false,
    followers: 0,
    knowledge: [],
    pilots: [],
    ...f
  }))
})

const prices: Record<string, Priced> = {
  sonnet: { pricing: { input: 2, cachedInput: 0.1, output: 10 } },
  haiku: {
    pricing: { input: 0.1, cachedInput: 0.01, output: 0.5 },
    longPrompt: { above: 100_000, input: 0.5, cachedInput: 0.05, output: 2.5 }
  }
}
const priceOf = (m: string): Priced => prices[m]
const req = (prompt: number, cost: number, model = 'sonnet'): Req => ({
  model,
  prompt,
  cached: prompt - 10_000,
  completion: 4_000,
  cost_usd: cost
})

describe('the followers’ forecast', () => {
  it('carries the pilots’ cost over as it is when the followers use the pilots’ model', () => {
    const out = forecast({
      summary: summary([
        { followers: 10, pilots: [pilot(1, ['sonnet']), pilot(2, ['sonnet'], [req(50_000, 1.5)])] }
      ]),
      followerModel: 'sonnet',
      priceOf,
      followerCapUsd: 5,
      budgetUsd: 30
    })
    expect(out.families[0].perFollowerUsd).toBe(1.5)
    expect(out.expectedUsd).toBe(15)
    expect(out.worstUsd).toBe(50)
    expect(out.leftUsd).toBe(26)
  })

  it('prices each request again in the tier its prompt falls in, the other legs as they were', () => {
    const at = (prompt: number) =>
      forecast({
        summary: summary([{ followers: 4, pilots: [pilot(3, ['sonnet'], [req(prompt, 2.5)])] }]),
        followerModel: 'haiku',
        priceOf,
        followerCapUsd: 5,
        budgetUsd: 0
      })
    // 150k prompt: Haiku's long-prompt tier against Sonnet's one price, $22 against $74 per million-mix.
    const long = at(150_000)
    expect(long.families[0].perFollowerUsd).toBeCloseTo(0.5 + 2.5 * (0.022 / 0.074), 6)
    expect(long.leftUsd).toBeNull()
    // A prompt below the threshold is priced in the short tier: about a fifth of the share.
    expect(at(90_000).families[0].perFollowerUsd).toBeCloseTo(0.5 + 2.5 * (0.0038 / 0.068), 6)
  })

  it('never goes above the cap, and prices tokens at the followers’ model where the pilot’s has no price', () => {
    const capped = forecast({
      summary: summary([{ followers: 2, pilots: [pilot(9, ['sonnet'])] }]),
      followerModel: 'sonnet',
      priceOf,
      followerCapUsd: 1.5,
      budgetUsd: 0
    })
    expect(capped.expectedUsd).toBe(3)
    const unpriced = forecast({
      summary: summary([{ followers: 1, pilots: [pilot(1, ['other'], [req(50_000, 1, 'other')])] }]),
      followerModel: 'haiku',
      priceOf,
      followerCapUsd: 5,
      budgetUsd: 0
    })
    expect(unpriced.expectedUsd).toBeCloseTo((10_000 * 0.1 + 40_000 * 0.01 + 4_000 * 0.5) / 1e6, 9)
  })

  it('gives only the bound when the followers’ model has no price, and skips released families', () => {
    const out = forecast({
      summary: summary([
        { followers: 3, pilots: [pilot(2, ['sonnet'], [req(50_000, 2)])] },
        { family: 'Soap', released: true, followers: 5, pilots: [pilot(2, ['sonnet'])] }
      ]),
      followerModel: 'unknown-model',
      priceOf,
      followerCapUsd: 1.5,
      budgetUsd: 10
    })
    expect(out.families).toHaveLength(1)
    expect(out.families[0].perFollowerUsd).toBeNull()
    expect(out.expectedUsd).toBeNull()
    expect(out.worstUsd).toBe(4.5)
    expect(out.basis).toMatch(/only the bound/)
  })

  it('reads a follower’s cost from what building the pilot cost, not from its revision', () => {
    const revised = { ...pilot(3, ['sonnet']), built_cost_usd: 1 }
    const out = forecast({
      summary: summary([{ followers: 10, pilots: [revised] }]),
      followerModel: 'sonnet',
      priceOf,
      followerCapUsd: 5,
      budgetUsd: 0
    })
    expect(out.families[0].perFollowerUsd).toBe(1)
  })
})
