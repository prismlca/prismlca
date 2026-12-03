import { describe, expect, it } from 'vitest'
import {
  defaultLead,
  keysAfterPick,
  leadPatch,
  pickPatch,
  storedAfterPick,
  storedWithLead,
  withLead
} from './indicatorOrder'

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

describe('the default lead', () => {
  const BIOGENIC = ['CML', 'climate change: biogenic', 'gwp-bio']
  const catalogue = [
    { method: ACID, recommended: true },
    { method: GWP, recommended: true },
    { method: EUT, recommended: true },
    { method: BIOGENIC }
  ]

  it('is a starred indicator with climate in its name, picked in any order', () => {
    expect(defaultLead([ACID, EUT, GWP].map(key), catalogue)).toBe(key(GWP))
  })

  it('needs the star: an unstarred climate indicator falls back to the first by name', () => {
    expect(defaultLead([EUT, BIOGENIC, ACID].map(key), catalogue)).toBe(key(ACID))
    expect(defaultLead([EUT, BIOGENIC].map(key), catalogue)).toBe(key(BIOGENIC))
  })

  it('is nothing for an empty list', () => {
    expect(defaultLead([], catalogue)).toBeUndefined()
  })

  it('leads a pick until the author chooses, and the choice then holds', () => {
    // Acidification was ticked first, as on the report that started this.
    const first = pickPatch({ methods: [], lead_chosen: false }, [key(ACID), key(GWP)], [], catalogue)
    expect(first.methods[0]).toEqual(GWP)
    const chosen = { ...leadPatch(first, key(ACID)) }
    expect(chosen).toEqual({ methods: [ACID, GWP], lead_chosen: true })
    const more = pickPatch(chosen, [key(EUT)], [], catalogue)
    expect(more).toEqual({ methods: [ACID, GWP, EUT] })
  })

  it('keeps the lead of a report stored before the choice was recorded', () => {
    expect(pickPatch({ methods: [ACID, GWP] }, [key(EUT)], [], catalogue)).toEqual({
      methods: [ACID, GWP, EUT]
    })
    // A new report says it has no choice yet, and the default leads.
    expect(
      pickPatch({ methods: [], lead_chosen: false }, [key(ACID), key(GWP)], [], catalogue).methods[0]
    ).toEqual(GWP)
  })

  it('hands the choice back when the chosen lead is taken out', () => {
    const after = pickPatch({ methods: [ACID, GWP, EUT], lead_chosen: true }, [], [key(ACID)], catalogue)
    expect(after).toEqual({ methods: [GWP, EUT], lead_chosen: false })
  })

  it('follows the same rule in a short report', () => {
    expect(keysAfterPick([], [key(ACID), key(GWP)], false, catalogue)).toEqual({
      keys: [key(GWP), key(ACID)],
      chosen: false
    })
    expect(keysAfterPick([key(ACID), key(GWP)], [key(ACID), key(GWP), key(EUT)], true, catalogue)).toEqual({
      keys: [key(ACID), key(GWP), key(EUT)],
      chosen: true
    })
    expect(keysAfterPick([key(ACID), key(GWP)], [key(GWP)], true, catalogue)).toEqual({
      keys: [key(GWP)],
      chosen: false
    })
  })
})
