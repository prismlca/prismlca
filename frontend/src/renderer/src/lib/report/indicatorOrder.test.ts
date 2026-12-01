import { describe, expect, it } from 'vitest'
import { storedAfterPick, storedWithLead, withLead } from './indicatorOrder'

const ACID = ['CML', 'acidification', 'a']
const GWP = ['CML', 'climate change', 'gwp']
const EUT = ['CML', 'eutrophication', 'e']
const GONE = ['Old family', 'land use', 'lu']
const key = (m: string[]): string => m.join(' / ')

describe('withLead', () => {
  const keys = [ACID, GWP, EUT].map(key)

  it('moves the chosen indicator to the front and keeps the others in their order', () => {
    expect(withLead(keys, key(EUT))).toEqual([key(EUT), key(ACID), key(GWP)])
  })

  it('leaves the list alone for the current lead or a key it does not hold', () => {
    expect(withLead(keys, keys[0])).toBe(keys)
    expect(withLead(keys, 'EF v3.1 / climate change / gwp')).toBe(keys)
  })
})

describe('storedWithLead', () => {
  it('reorders the stored methods themselves, keeping one the catalogue does not know', () => {
    expect(storedWithLead([GONE, ACID, GWP], key(GWP))).toEqual([GWP, GONE, ACID])
  })

  it('changes nothing when the chosen one was removed before the write ran', () => {
    expect(storedWithLead([ACID, GWP], key(EUT))).toEqual([ACID, GWP])
  })
})

describe('storedAfterPick', () => {
  const catalogue = [ACID, GWP, EUT].map((method) => ({ method }))

  it('appends what was added from the catalogue and keeps an unknown stored method', () => {
    expect(storedAfterPick([GONE, ACID], [key(EUT)], [], catalogue)).toEqual([GONE, ACID, EUT])
  })

  it('takes out what was removed and adds nothing twice', () => {
    expect(storedAfterPick([ACID, GWP], [key(GWP)], [key(ACID)], catalogue)).toEqual([GWP])
  })
})
