/** How a knowledge entry's scope reads in the release, the knowledge base and the entry's panel. */
import { describe, expect, it } from 'vitest'
import { readableText, scopeText } from './knowledgeApi'

const scope = (over: Record<string, string>): Record<string, string> => ({
  family: '',
  material: '',
  process: '',
  region: '',
  period: '',
  ...over
})

describe('the scope of a knowledge entry', () => {
  it('says an entry without a family reaches every family, also when it names a process', () => {
    expect(scopeText(scope({}))).toBe('every family')
    expect(scopeText(scope({ process: 'packaging' }))).toBe('every family · process packaging')
  })

  it('names the family first, then the other parts', () => {
    expect(scopeText(scope({ family: 'Liquid soap', region: 'DE' }))).toBe('Liquid soap · region DE')
  })
})

describe('the datasets an entry cites by code', () => {
  const glycerine = '277e4bda8555d41bdd04d99f78083c7c'
  const water = '5b4cafce9248810a07047823753425a0'
  const datasets = {
    [glycerine]: { name: 'market for glycerine', location: 'RER' },
    [water]: { name: 'market for tap water', location: 'Europe without Switzerland' }
  }

  it('drops a bracketed code right after the name it stands for', () => {
    expect(readableText(`glycerine -> market for glycerine RER (${glycerine}); salt`, datasets)).toBe(
      'glycerine -> market for glycerine RER; salt'
    )
  })

  it('drops a code in a list after the name, with its comma and the word "code"', () => {
    expect(readableText(`'market for glycerine' (RER, code ${glycerine}, about 1.7 kg)`, datasets)).toBe(
      "'market for glycerine' (RER, about 1.7 kg)"
    )
    expect(readableText(`'market for glycerine' (RER, ${glycerine})`, datasets)).toBe(
      "'market for glycerine' (RER)"
    )
    expect(readableText(`market for glycerine RER ${glycerine}; salt`, datasets)).toBe(
      'market for glycerine RER; salt'
    )
  })

  it('names each of two variants cited after one name, and a location the text gets wrong', () => {
    const ch = 'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa'
    const rer = 'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb'
    const variants = {
      [ch]: { name: 'market for tap water', location: 'CH' },
      [rer]: { name: 'market for tap water', location: 'RER' }
    }
    expect(readableText(`Use market for tap water (${ch}), not (${rer}).`, variants)).toBe(
      'Use market for tap water (market for tap water, CH), not (market for tap water, RER).'
    )
    expect(readableText(`market for glycerine GLO ${glycerine}`, datasets)).toBe(
      'market for glycerine GLO (market for glycerine, RER)'
    )
    // Words between the name and the code: the code is a reference of its own and gets its name.
    expect(readableText(`market for glycerine RER is available; use (${glycerine}).`, datasets)).toBe(
      'market for glycerine RER is available; use (market for glycerine, RER).'
    )
    // A location is a word of its own: "CH" in "CHEMICAL" does not count.
    expect(readableText(`market for tap water CHEMICAL (${ch})`, variants)).toBe(
      'market for tap water CHEMICAL (market for tap water, CH)'
    )
  })

  it('names the dataset where the text before does not', () => {
    expect(readableText(`aqua (${water}) as remainder`, datasets)).toBe(
      'aqua (market for tap water, Europe without Switzerland) as remainder'
    )
    expect(readableText(`glycerol RER ${glycerine} + water`, datasets)).toBe(
      'glycerol RER (market for glycerine, RER) + water'
    )
    expect(readableText(`tap water market (Europe without Switzerland, ${water}) for aqua`, datasets)).toBe(
      'tap water market (Europe without Switzerland, market for tap water, Europe without Switzerland) for aqua'
    )
  })

  it('keeps a code no dataset answers to, and a text without names as it is', () => {
    const unknown = 'ffffffffffffffffffffffffffffffff'
    expect(readableText(`proxy (${unknown}).`, datasets)).toBe(`proxy (${unknown}).`)
    expect(readableText(`proxy (${glycerine}).`, undefined)).toBe(`proxy (${glycerine}).`)
  })
})
