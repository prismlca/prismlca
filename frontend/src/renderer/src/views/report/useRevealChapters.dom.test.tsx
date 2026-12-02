import { describe, expect, it, vi } from 'vitest'
import { renderHook } from '@testing-library/react'
import useRevealChapters from './useRevealChapters'

/** After a write the chapter list opens and comes into view — only for the author still looking at it. */
function setup(initial: { writingChapters: boolean; active: boolean; base: string }) {
  const open = vi.fn()
  const view = renderHook((p: typeof initial) => useRevealChapters({ ...p, open, elementId: 'x' }), {
    initialProps: initial
  })
  return { open, ...view }
}

describe('revealing the chapters after a write', () => {
  it('opens the chapter group when a write ends on the open report', () => {
    const { open, rerender } = setup({ writingChapters: true, active: true, base: 'a' })
    expect(open).not.toHaveBeenCalled()
    rerender({ writingChapters: false, active: true, base: 'a' })
    expect(open).toHaveBeenCalledTimes(1)
  })

  it('leaves the page alone when the author has moved to another page', () => {
    const { open, rerender } = setup({ writingChapters: true, active: false, base: 'a' })
    rerender({ writingChapters: false, active: false, base: 'a' })
    expect(open).not.toHaveBeenCalled()
  })

  it('leaves another report alone that the author switched to meanwhile', () => {
    const { open, rerender } = setup({ writingChapters: true, active: true, base: 'a' })
    rerender({ writingChapters: false, active: true, base: 'b' })
    expect(open).not.toHaveBeenCalled()
  })

  it('leaves another report alone when the author switched while the write ran', () => {
    const { open, rerender } = setup({ writingChapters: true, active: true, base: 'a' })
    rerender({ writingChapters: true, active: true, base: 'b' })
    rerender({ writingChapters: false, active: true, base: 'b' })
    expect(open).not.toHaveBeenCalled()
  })

  it('does nothing when no write ran', () => {
    const { open, rerender } = setup({ writingChapters: false, active: true, base: 'a' })
    rerender({ writingChapters: false, active: true, base: 'a' })
    expect(open).not.toHaveBeenCalled()
  })
})
