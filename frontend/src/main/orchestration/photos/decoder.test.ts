import { describe, expect, it, vi } from 'vitest'

vi.mock('electron', () => ({ BrowserWindow: class {}, nativeImage: {}, session: {} }))

import { bitmapFrom } from './decoder'

const answer = (width: number, height: number, bytes: number[]): unknown => ({
  width,
  height,
  rgba: Buffer.from(bytes).toString('base64')
})

describe('bitmapFrom', () => {
  it('puts blue first and makes every pixel opaque', () => {
    const { bitmap } = bitmapFrom(answer(2, 1, [1, 2, 3, 0, 4, 5, 6, 7]))
    expect([...bitmap]).toEqual([3, 2, 1, 255, 6, 5, 4, 255])
  })

  it.each([
    ['nothing', undefined],
    ['fewer pixels than it says', answer(2, 2, [1, 2, 3, 4])],
    ['more pixels than it says', answer(1, 1, [1, 2, 3, 4, 5, 6, 7, 8])],
    ['a size over the limit', answer(5000, 1, [1, 2, 3, 4])],
    ['a size that is no number', { width: '1', height: 1, rgba: 'AQIDBA==' }],
    ['a broken size', { width: 1.5, height: 1, rgba: 'AQIDBA==' }],
    ['text for pixels', { width: 1, height: 1, rgba: '<<<<<<<<' }]
  ])('refuses %s', (_what, a) => {
    expect(() => bitmapFrom(a)).toThrow('could not be read')
  })
})
