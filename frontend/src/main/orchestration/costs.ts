/**
 * A batch run's money across its workers: what it has spent, what each attempt in flight holds back, and
 * whether one more attempt fits the budget.
 *
 * An attempt may spend up to what is left of its product's cap: its cost guard trips there. But the guard
 * only hears a request's cost once the request is over, and a turn can have several requests in flight at
 * once (the main loop and its research legs), so an attempt can end above its cap by what those requests
 * cost. Each attempt therefore holds back its cap's rest plus a surcharge for them (`surchargeOf`), and an
 * attempt starts only when the budget still holds that beside everything the other workers hold back. The
 * budget's hard line is the spend itself: once it is reached, the run stops every turn at once. A request
 * that ends without the provider's report — stopped by the trip, or failed — is booked with its estimated
 * cost (ai/providers/unreportedUsage.ts), so the money an attempt held back is not released with it unpaid.
 *
 * What one request costs comes from the ledger (backend orchestration/ledger.py): the dearest request the
 * portfolio's runs have booked so far. That is a measure, not a limit — no request is refused for its
 * price — so a request dearer than the surcharge assumed raises it for every product admitted after it.
 */

import type { RunPreview } from '../../shared/orchestration'

/** A product's cost cap when the profile names none. */
export const DEFAULT_CAP_USD = 4
/** Products built at a time when the profile names no number (backend orchestration/profile_format.py,
 *  DEFAULT_CONCURRENCY). */
export const DEFAULT_WORKERS = 4
/** Below this, an attempt is not started: the cost guard reads a non-positive limit as "the setting's". */
export const MIN_ATTEMPT_USD = 0.05
/** Products built at a time at most: the profile's 1 to 8 (backend orchestration/profile_format.py). */
export const MAX_WORKERS = 8
/** Requests in flight per product being built, counted over the whole run: the run admits at most workers ×
 *  this many at once with the provider (batchRun.ts, `setLimit`). One product's turn can hold more of them
 *  than three — research calls run side by side, and `research_bom` sends a leg per component at once — while
 *  the others hold fewer. So the run's worst overrun (`worstOverrun`) holds as long as no request costs more
 *  than the surcharge assumes, but a single product can end further above its own cap than one surcharge. */
export const LEGS_AT_ONCE = 3
/** The surcharge before the ledger knows a request: this share of the cap. */
const SURCHARGE_SHARE = 0.1

const cents = (usd: number): number => Math.ceil(usd * 100 - 1e-9) / 100

/** What each attempt holds back beyond its cap: the requests it may have in flight when the cap trips,
 *  each as dear as the dearest one booked so far — never less than a tenth of the cap. */
export const surchargeOf = (dearestUsd: number, capUsd: number): number =>
  cents(Math.max(LEGS_AT_ONCE * Math.max(0, dearestUsd), SURCHARGE_SHARE * capUsd))

/** How far over its budget a run can end at most: every worker's requests in flight at once. */
export const worstOverrun = (workers: number, surchargeUsd: number): number => cents(workers * surchargeUsd)

export const usd = (n: number): string => `$${n.toFixed(2)}`

/** What a run of `products` would hold back under this profile, said before it starts. `queued`: all the
 *  products the run takes when some of them cost nothing (a work order's plan steps) — the run's workers and
 *  its request limit, and so its worst overrun, count them too (scheduler.ts). */
export function previewOf(
  profile: {
    concurrency?: number
    budget_usd?: number
    cost_cap_per_product_usd?: { pilot?: number; follower?: number }
  },
  products: number,
  dearestUsd: number,
  requests: number,
  queued: number = products
): RunPreview {
  const workers = Math.max(
    1,
    Math.min(profile.concurrency || DEFAULT_WORKERS, MAX_WORKERS, Math.max(1, queued))
  )
  const ownCap = profile.cost_cap_per_product_usd?.pilot || 0
  const capUsd = ownCap || DEFAULT_CAP_USD
  const surchargeUsd = surchargeOf(dearestUsd, capUsd)
  return {
    products,
    workers,
    budgetUsd: profile.budget_usd ?? 0,
    capUsd,
    capSource: ownCap ? 'profile' : 'default',
    surchargeUsd,
    overrunUsd: worstOverrun(workers, surchargeUsd),
    dearestUsd,
    requests
  }
}

/** A follower's cap under this profile, and where it comes from (taskWork.ts `capOf` for a follower). */
export function followerCap(profile: { cost_cap_per_product_usd?: { pilot?: number; follower?: number } }): {
  usd: number
  source: 'profile' | 'pilot' | 'default'
} {
  const caps = profile.cost_cap_per_product_usd
  if (caps?.follower) return { usd: caps.follower, source: 'profile' }
  if (caps?.pilot) return { usd: caps.pilot, source: 'pilot' }
  return { usd: DEFAULT_CAP_USD, source: 'default' }
}

/** Whether one more attempt fits: it does; not now (wait for another worker's attempt to end); or not at
 *  all (nothing else holds money back, and still it does not fit). */
export type Admission = 'ok' | 'wait' | 'full'

interface Hold {
  reserved: number
  spent: number
}

export class BudgetBook {
  private readonly holds = new Map<string, Hold>()
  /** What the run had spent before plus every cost this process has heard of. */
  private localUsd: number
  /** The highest spend the backend has answered a booking with. Bookings of several workers can be
   *  answered out of order, so an answer is never added to the local count, only compared with it. */
  private confirmedUsd = 0
  private surchargeUsd: number

  /**
   * @param budget the run's budget; 0 means none, and nothing is held back
   * @param spent what the run has spent before this process works on it
   */
  constructor(
    readonly budget: number,
    spent: number,
    surcharge: number
  ) {
    this.localUsd = spent
    this.surchargeUsd = surcharge
  }

  get spent(): number {
    return Math.max(this.localUsd, this.confirmedUsd)
  }

  /** What each attempt holds back beyond its cap: `surchargeOf` at the start, more once a request was
   *  dearer than a third of it. */
  get surcharge(): number {
    return this.surchargeUsd
  }

  /** What the attempts in flight may still spend. */
  heldBack(): number {
    let sum = 0
    for (const h of this.holds.values()) sum += Math.max(0, h.reserved - h.spent)
    return sum
  }

  /** What an attempt that may spend `capLeft` holds back. */
  need(capLeft: number): number {
    return capLeft + this.surcharge
  }

  /** Hold back what the attempt `key` may spend, if the budget has room for it. */
  admit(key: string, capLeft: number): Admission {
    if (this.budget > 0) {
      const others = this.heldBack() - this.heldBy(key)
      if (this.spent + others + this.need(capLeft) > this.budget + 1e-9) {
        this.holds.delete(key)
        return this.holds.size ? 'wait' : 'full'
      }
    }
    this.holds.set(key, { reserved: this.need(capLeft), spent: 0 })
    return 'ok'
  }

  /** A request of attempt `key` cost `cost`; `spentNow` is the run's spend as the backend booked it. */
  booked(key: string, cost: number, spentNow: number | null): void {
    const h = this.holds.get(key)
    const add = Math.max(0, cost)
    if (h) h.spent += add
    this.localUsd += add
    if (spentNow !== null) this.confirmedUsd = Math.max(this.confirmedUsd, spentNow)
    this.surchargeUsd = Math.max(this.surchargeUsd, cents(LEGS_AT_ONCE * add))
  }

  /** The attempt `key` has ended at `total` (its own count): what the bookings missed is spent now, and
   *  nothing is held back for it any more. */
  release(key: string, total?: number): void {
    const h = this.holds.get(key)
    if (h && total !== undefined && total > h.spent) this.localUsd += total - h.spent
    this.holds.delete(key)
  }

  /** The hard line: the run has spent its budget. */
  over(): boolean {
    return this.budget > 0 && this.spent >= this.budget
  }

  /** Why the budget holds no further attempt, said when the run pauses for it. */
  fullNote(capLeft: number): string {
    return (
      `The run’s budget of ${usd(this.budget)} cannot hold another product: ${usd(Math.max(0, this.budget - this.spent))} ` +
      `is left, and a product may need up to ${usd(this.need(capLeft))} (${usd(capLeft)} of its cap and ` +
      `${usd(this.surcharge)} for requests still in flight when the cap trips). A run keeps the budget it ` +
      'started with: to spend more, cancel the rest and start a new run with a larger budget in the profile.'
    )
  }

  overNote(): string {
    return `The run has spent its budget of ${usd(this.budget)}: every product in hand was stopped where it was.`
  }

  private heldBy(key: string): number {
    const h = this.holds.get(key)
    return h ? Math.max(0, h.reserved - h.spent) : 0
  }
}
