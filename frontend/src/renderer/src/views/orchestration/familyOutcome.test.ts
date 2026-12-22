import { describe, expect, it } from 'vitest'

import { keptLine, movedLine } from './familyOutcome'

describe('the line after a family report is answered', () => {
  it('says when a moved product is not built in its run, so a person starts a new one', () => {
    const res = { answered: ['D-1'], family: 'Toothpaste' }
    expect(movedLine('D-1', { ...res, tasks: [{ to: 'queued' }] })).toBe(
      'D-1: 1 product moved to “Toothpaste”.'
    )
    expect(movedLine('D-1', { ...res, tasks: [{ to: 'cancelled' }] })).toBe(
      'D-1: 1 product moved to “Toothpaste”. It is not built in this run: a new run with it builds it in “Toothpaste”.'
    )
    const three = { answered: ['D-1', 'D-2', 'D-3'], family: 'Toothpaste' }
    expect(
      movedLine('D-1', { ...three, tasks: [{ to: 'queued' }, { to: 'cancelled' }, { to: 'cancelled' }] })
    ).toContain(
      '3 products moved to “Toothpaste”. 2 of them are not built in this run: a new run with them builds them'
    )
    expect(keptLine('D-1', { ...three, tasks: [] })).toBe('D-1: 3 products kept in “Toothpaste”.')
  })
})
