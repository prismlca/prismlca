import { describe, expect, it } from 'vitest'

import { BudgetBook, followerCap, previewOf } from './costs'

/** A run's money across its workers: every cost counted once, and a margin that grows with what is seen. */
describe('the budget book', () => {
  it('counts what is spent once, whatever order the backend answers the bookings in', () => {
    const book = new BudgetBook(10, 0.5, 0.3)
    expect(book.admit('a', 1)).toBe('ok')
    expect(book.admit('b', 1)).toBe('ok')
    // Two requests of $1 each; the answer to the second ($2.50 in all) arrives before the first's ($1.50).
    book.booked('b', 1, 2.5)
    book.booked('a', 1, 1.5)
    expect(book.spent).toBe(2.5)
    // An attempt's own count beyond its bookings is spent too, once.
    book.release('a', 1.2)
    book.release('a', 1.2)
    expect(book.spent).toBeCloseTo(2.7)
  })

  it('a request dearer than the surcharge assumed raises it for the products admitted after it', () => {
    const book = new BudgetBook(10, 0, 0.3)
    book.admit('a', 1)
    book.booked('a', 0.05, 0.05)
    expect(book.surcharge).toBe(0.3)
    book.booked('a', 0.25, 0.3)
    expect(book.surcharge).toBe(0.75)
    expect(book.need(1)).toBe(1.75)
  })
})

/** What a run says before it starts holds for the run as it will work. */
describe('the preview of a run', () => {
  const profile = { concurrency: 4, budget_usd: 20, cost_cap_per_product_usd: { pilot: 2 } }

  it('counts the products that cost nothing among the workers whose requests run at once', () => {
    // One target goes to the AI worker, three follow the plan: the run has four workers, and its request
    // limit is theirs, so the one AI target may have all of them in flight.
    const p = previewOf(profile, 1, 0, 0, 4)
    expect(p).toMatchObject({ products: 1, workers: 4, capUsd: 2, surchargeUsd: 0.2, overrunUsd: 0.8 })
    expect(previewOf(profile, 1, 0, 0).workers).toBe(1)
  })

  it('builds up to twelve products at a time, and no more', () => {
    expect(previewOf({ ...profile, concurrency: 12 }, 23, 0, 0).workers).toBe(12)
    expect(previewOf({ ...profile, concurrency: 13 }, 23, 0, 0).workers).toBe(12)
  })

  it('names where a cap comes from when the profile leaves it at 0', () => {
    expect(previewOf({}, 2, 0, 0)).toMatchObject({ capUsd: 4, capSource: 'default', workers: 2 })
    expect(followerCap({ cost_cap_per_product_usd: { pilot: 2 } })).toEqual({ usd: 2, source: 'pilot' })
    expect(followerCap({})).toEqual({ usd: 4, source: 'default' })
    expect(followerCap({ cost_cap_per_product_usd: { follower: 1.5 } })).toEqual({
      usd: 1.5,
      source: 'profile'
    })
  })
})
