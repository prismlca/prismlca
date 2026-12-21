import { describe, expect, it } from 'vitest'
import { readWith } from './numberFormat'

describe('readWith', () => {
  it('names the format a value that reads two ways was read with', () => {
    expect(readWith('decimal_comma')).toBe('read with a decimal comma')
    expect(readWith('decimal_point')).toBe('read with a decimal point')
  })
})
