/**
 * What a run's followers would cost, said at the pilots' release: read from what the pilots of each family
 * cost, carried over to the followers' model, and never above a follower's cap.
 *
 * Only what this computer knows goes in — the ledger's requests and the list prices kept with the app — so
 * the forecast asks nothing of the network. A pilot's own requests are priced again under the followers'
 * model, each in the price tier its prompt falls in and with its cache reads at their price: a cheap model
 * that bills long prompts higher is not taken at its short-prompt price. What the other legs cost (research,
 * review) carries over as it is. Where the followers' model has no list price here there is no expectation,
 * only the bound: every follower at its cap.
 */
import type { PilotSummary, RunForecast } from '../../shared/orchestration'
import { priceFor } from '../ai/directModels'
import type { AiModel } from '../ai/models'
import { usd } from './costs'

export type Priced = Pick<AiModel, 'pricing' | 'priceChanges' | 'longPrompt'> | null | undefined
type Pilot = PilotSummary['families'][0]['pilots'][0]
type Request = NonNullable<Pilot['main_requests']>[0]

export interface ForecastInput {
  summary: PilotSummary
  /** The model the followers work with. */
  followerModel: string
  /** A model's list prices, where this computer keeps them. */
  priceOf: (model: string) => Priced
  followerCapUsd: number
  /** A pilot's cap, which one sent back for revision has anew. */
  pilotCapUsd?: number
  budgetUsd: number
}

/** A request's tokens at a model's list price: the tier its prompt falls in, cache reads at their price. */
function tokenCost(m: NonNullable<Priced>, r: Request): number | null {
  const p = priceFor(m, r.prompt)
  if (!p) return null
  const cached = Math.min(r.cached, r.prompt)
  return ((r.prompt - cached) * p.input + cached * (p.cachedInput ?? p.input) + r.completion * p.output) / 1e6
}

/** What building the pilot cost, without what revising it added (its requests come without those already). */
const builtFor = (p: Pilot): number => p.built_cost_usd ?? p.cost_usd

/** What the pilot would have cost had its own requests gone to `follower`; null when that has no price. */
function carried(p: Pilot, follower: string, priceOf: ForecastInput['priceOf']): number | null {
  const requests = p.main_requests ?? []
  const cost = builtFor(p)
  if (!requests.length) return p.models.length && p.models.every((m) => m === follower) ? cost : null
  const mine = priceOf(follower)
  let booked = 0
  let moved = 0
  for (const r of requests) {
    booked += r.cost_usd
    if (r.model === follower) {
      moved += r.cost_usd
      continue
    }
    const after = mine ? tokenCost(mine, r) : null
    if (after === null) return null
    const theirs = priceOf(r.model)
    const before = theirs ? tokenCost(theirs, r) : null
    // The booked cost scaled by the two token prices keeps what the ledger knew beyond the tokens (cache
    // writes, searches); without the pilot model's price, the tokens at the followers' price alone.
    moved += before && r.cost_usd > 0 ? r.cost_usd * (after / before) : after
  }
  return Math.max(0, cost - booked) + moved
}

export function forecast(x: ForecastInput): RunForecast {
  let known = true
  const families = x.summary.families
    .filter((f) => !f.released && f.followers > 0)
    .map((f) => {
      const each = f.pilots.filter((p) => builtFor(p) > 0).map((p) => carried(p, x.followerModel, x.priceOf))
      const mean =
        each.length && each.every((c) => c !== null)
          ? each.reduce((s: number, c) => s + (c ?? 0), 0) / each.length
          : null
      const perFollowerUsd = mean !== null ? Math.min(x.followerCapUsd, mean) : null
      if (perFollowerUsd === null) known = false
      return { family: f.family, followers: f.followers, perFollowerUsd }
    })
  const followers = families.reduce((s, f) => s + f.followers, 0)
  const expectedUsd = known ? families.reduce((s, f) => s + f.followers * (f.perFollowerUsd ?? 0), 0) : null
  const leftUsd = x.budgetUsd > 0 ? Math.max(0, x.budgetUsd - x.summary.spent_usd) : null
  const basis = !followers
    ? 'No followers wait.'
    : expectedUsd !== null
      ? `The pilots' requests priced again for ${x.followerModel}; each follower at most ${usd(x.followerCapUsd)}.`
      : `The pilots' costs do not carry over to ${x.followerModel} here (no list price on this computer): ` +
        `only the bound, every follower at its cap of ${usd(x.followerCapUsd)}.`
  return {
    families,
    expectedUsd,
    worstUsd: followers * x.followerCapUsd,
    pilotCapUsd: x.pilotCapUsd,
    leftUsd,
    basis
  }
}
