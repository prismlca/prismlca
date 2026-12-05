import { useEffect, useState } from 'react'
import { scrollParent } from './useNearViewport'

/**
 * A long list shown `step` items at a time: the first step at once, the next whenever the sentinel — an
 * element rendered after the shown items while more remain — comes within `margin` pixels of view in the
 * box that scrolls it. Laying out a whole list costs in proportion to its length (a thousand model cards
 * are thousands of nodes), and what anybody reads first is its top.
 *
 * The sentinel is passed back as a callback ref, so the observer follows the element itself: one that
 * appears only later (a list that grows past one step, a search widened again) is watched from the render
 * that mounts it. The observer is the browser's own notification, not a poll, and it is made again after
 * each step, so a box tall enough to show the sentinel again keeps filling. `reset` (any value) starts over
 * at one step — a new search shows its top, not the depth the previous list was scrolled to. Without
 * IntersectionObserver (tests) everything is shown.
 */
export function useStepwise(
  step: number,
  reset?: unknown,
  margin = 300
): [shown: number, sentinel: (el: HTMLDivElement | null) => void] {
  const all = typeof IntersectionObserver === 'undefined'
  const [shown, setShown] = useState(all ? Infinity : step)
  const [sentinel, setSentinel] = useState<HTMLDivElement | null>(null)
  useEffect(() => {
    if (!all) setShown(step)
  }, [reset, step, all])
  useEffect(() => {
    if (!sentinel || all) return
    const io = new IntersectionObserver(
      (seen) => {
        if (seen.some((e) => e.isIntersecting)) setShown((n) => n + step)
      },
      { root: scrollParent(sentinel), rootMargin: `${margin}px` }
    )
    io.observe(sentinel)
    return () => io.disconnect()
  }, [sentinel, shown, step, margin, all])
  return [shown, setSentinel]
}
