import { useEffect, useRef } from 'react'

type KeyLike = Pick<KeyboardEvent, 'key' | 'code'>

/** A key's name: a letter as the layout has it (the physical key's on a non-Latin layout), any other key by
 *  its physical name, the left and right modifier counting as one. */
export function keyName(e: KeyLike): string {
  if (/^[a-z]$/i.test(e.key)) return e.key.toLowerCase()
  const letter = /^Key([A-Z])$/.exec(e.code)
  if (letter) return letter[1].toLowerCase()
  return (e.code || e.key).replace(/^(Shift|Control|Alt|Meta|OS)(Left|Right)$/, '$1').toLowerCase()
}

/** FNV-1a over the distinct names in alphabetical order: the order the keys came in does not count. */
export function chordDigest(names: Iterable<string>): number {
  let h = 0x811c9dc5
  const text = [...new Set(names)].sort().join('+')
  for (let i = 0; i < text.length; i++) {
    h ^= text.charCodeAt(i)
    h = Math.imul(h, 0x01000193) >>> 0
  }
  return h
}

export interface ChordState {
  held: readonly string[]
  pressed: readonly string[]
}

export const NO_CHORD: ChordState = { held: [], pressed: [] }

const plus = (list: readonly string[], name: string): readonly string[] =>
  list.includes(name) ? list : [...list, name]

/** Every key pressed since the keyboard was last let go entirely: together, or one after another while
 *  another key stays held. Held keys are tracked by their physical key, because a letter's name can change
 *  between its keydown and its keyup when a modifier is let go first. */
export function nextChord(state: ChordState, e: KeyLike & Pick<KeyboardEvent, 'type'>): ChordState {
  const physical = e.code || keyName(e)
  if (e.type === 'keydown')
    return { held: plus(state.held, physical), pressed: plus(state.pressed, keyName(e)) }
  if (e.type !== 'keyup') return state
  const held = state.held.filter((k) => k !== physical)
  return held.length ? { held, pressed: state.pressed } : NO_CHORD
}

/** Calls `onMatch` when the keys of one chord have the digest `digest`, while `active`. */
export function useKeyChord(digest: number, active: boolean, onMatch: () => void): void {
  const match = useRef(onMatch)
  match.current = onMatch
  useEffect(() => {
    if (!active) return
    let state = NO_CHORD
    const onKey = (e: KeyboardEvent): void => {
      state = nextChord(state, e)
      if (e.type === 'keydown' && chordDigest(state.pressed) === digest) {
        state = NO_CHORD
        match.current()
      }
    }
    // A key let go while the window had no focus never arrives as a keyup.
    const onBlur = (): void => {
      state = NO_CHORD
    }
    window.addEventListener('keydown', onKey, true)
    window.addEventListener('keyup', onKey, true)
    window.addEventListener('blur', onBlur)
    return () => {
      window.removeEventListener('keydown', onKey, true)
      window.removeEventListener('keyup', onKey, true)
      window.removeEventListener('blur', onBlur)
    }
  }, [digest, active])
}
