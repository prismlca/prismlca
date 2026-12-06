import { describe, expect, it } from 'vitest'

import { BudgetBook } from './costs'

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
