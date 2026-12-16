import { describe, expect, it, vi } from 'vitest'
import { fireEvent, renderHook } from '@testing-library/react'

import { chordDigest, keyName, nextChord, NO_CHORD, useKeyChord } from './keyChord'

const ALT_XY = chordDigest(['alt', 'x', 'y'])

const codeOf = (key: string): string => (key.length === 1 ? `Key${key.toUpperCase()}` : `${key}Left`)
const down = (key: string): void => {
  fireEvent.keyDown(window, { key, code: codeOf(key) })
}
const up = (key: string): void => {
  fireEvent.keyUp(window, { key, code: codeOf(key) })
}

describe('the digest', () => {
  it('does not depend on the order or on repeats', () => {
    expect(chordDigest(['y', 'alt', 'x'])).toBe(ALT_XY)
    expect(chordDigest(['x', 'x', 'alt', 'y'])).toBe(ALT_XY)
    expect(chordDigest(['alt', 'x'])).not.toBe(ALT_XY)
    expect(chordDigest(['alt', 'x', 'y', 'z'])).not.toBe(ALT_XY)
  })
})

describe('the name of a key', () => {
  it('is the layout letter, upper case included, and the physical key on a non-Latin layout', () => {
    expect(keyName({ key: 'X', code: 'KeyX' })).toBe('x')
    expect(keyName({ key: 'z', code: 'KeyY' })).toBe('z')
    expect(keyName({ key: 'ч', code: 'KeyX' })).toBe('x')
  })

  it('is the physical key for anything else, a left and right modifier as one, other keys apart', () => {
    expect(keyName({ key: 'Alt', code: 'AltLeft' })).toBe('alt')
    expect(keyName({ key: 'Alt', code: 'AltRight' })).toBe('alt')
    expect(keyName({ key: 'ArrowLeft', code: 'ArrowLeft' })).not.toBe(
      keyName({ key: 'ArrowRight', code: 'ArrowRight' })
    )
    expect(keyName({ key: '!', code: 'Digit1' })).toBe(keyName({ key: '1', code: 'Digit1' }))
  })
})

describe('the keys of one chord', () => {
  const ev = (type: string, key: string) => ({ type, key, code: codeOf(key) })

  it('collect while any key stays held, and start over once all are let go', () => {
    let s = nextChord(NO_CHORD, ev('keydown', 'Alt'))
    s = nextChord(s, ev('keydown', 'x'))
    s = nextChord(s, ev('keyup', 'x'))
    s = nextChord(s, ev('keydown', 'y'))
    expect(s.pressed).toEqual(['alt', 'x', 'y'])
    s = nextChord(s, ev('keyup', 'y'))
    s = nextChord(s, ev('keyup', 'Alt'))
    expect(s).toEqual(NO_CHORD)
  })

  it('let go a key whose letter changed between keydown and keyup, as when the modifier went first', () => {
    let s = nextChord(NO_CHORD, ev('keydown', 'Alt'))
    s = nextChord(s, { type: 'keydown', key: 'ω', code: 'KeyY' })
    expect(s.pressed).toEqual(['alt', 'y'])
    s = nextChord(s, ev('keyup', 'Alt'))
    s = nextChord(s, { type: 'keyup', key: 'z', code: 'KeyY' })
    expect(s).toEqual(NO_CHORD)
  })
})

describe('useKeyChord', () => {
  it('fires for keys pressed together', () => {
    const onMatch = vi.fn()
    renderHook(() => useKeyChord(ALT_XY, true, onMatch))
    down('Alt')
    down('y')
    expect(onMatch).not.toHaveBeenCalled()
    down('x')
    expect(onMatch).toHaveBeenCalledTimes(1)
  })

  it('fires for keys pressed one after another while one stays held', () => {
    const onMatch = vi.fn()
    renderHook(() => useKeyChord(ALT_XY, true, onMatch))
    down('Alt')
    down('x')
    up('x')
    down('y')
    expect(onMatch).toHaveBeenCalledTimes(1)
  })

  it('does not fire when every key was let go in between, or another key came in', () => {
    const onMatch = vi.fn()
    renderHook(() => useKeyChord(ALT_XY, true, onMatch))
    down('Alt')
    down('x')
    up('x')
    up('Alt')
    down('y')
    expect(onMatch).not.toHaveBeenCalled()
    up('y')
    down('Alt')
    down('w')
    down('x')
    down('y')
    expect(onMatch).not.toHaveBeenCalled()
  })

  it('starts over when the window loses focus', () => {
    const onMatch = vi.fn()
    renderHook(() => useKeyChord(ALT_XY, true, onMatch))
    down('Alt')
    down('x')
    fireEvent.blur(window)
    down('y')
    expect(onMatch).not.toHaveBeenCalled()
  })

  it('listens only while active', () => {
    const onMatch = vi.fn()
    const { rerender, unmount } = renderHook(({ active }) => useKeyChord(ALT_XY, active, onMatch), {
      initialProps: { active: false }
    })
    const chord = (): void => {
      down('Alt')
      down('x')
      down('y')
      up('y')
      up('x')
      up('Alt')
    }
    chord()
    expect(onMatch).not.toHaveBeenCalled()
    rerender({ active: true })
    chord()
    expect(onMatch).toHaveBeenCalledTimes(1)
    unmount()
    chord()
    expect(onMatch).toHaveBeenCalledTimes(1)
  })
})
