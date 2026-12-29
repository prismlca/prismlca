import { useEffect, useRef, type RefObject } from 'react'

/** Deep enough to hit without aiming, shallow enough that the list is not permanently scrolling while the
 *  pointer crosses it on the way to a folder near the top. */
const EDGE = 64
/** Pixels per SECOND, not per frame: per frame would tie the speed to the display's refresh rate. */
const MAX = 620
/** The far edge of the zone still creeps rather than doing nothing at all. */
const MIN = 60

/**
 * Scrolls a list while something is dragged near its top or bottom edge.
 *
 * A drag cannot reach a folder that is scrolled out of sight: the list has no scrollbar under the cursor
 * while a card is in the air, and the wheel does nothing during an HTML5 drag.
 *
 * It has to be a loop, not a reaction to `dragover`: the whole point is to keep scrolling while the pointer
 * is held still at the edge. `dragover` therefore only sets a speed (`near`), and an animation frame does
 * the moving until the speed goes back to zero — when the pointer leaves the edge, or on `stop`.
 */
export function useEdgeScroll(list: RefObject<HTMLElement | null>): {
  near: (clientY: number) => void
  stop: () => void
} {
  const speed = useRef(0)
  const frame = useRef<number | null>(null)

  const stop = (): void => {
    speed.current = 0
    if (frame.current != null) cancelAnimationFrame(frame.current)
    frame.current = null
  }
  useEffect(() => stop, [])

  const near = (clientY: number): void => {
    const box = list.current?.getBoundingClientRect()
    if (!box) return
    const fromTop = clientY - box.top
    const fromBottom = box.bottom - clientY
    // Squared, not linear: entering the zone nudges, pressing into it hurries.
    const ramp = (d: number): number => Math.max(MIN, ((EDGE - d) / EDGE) ** 2 * MAX)
    speed.current = fromTop < EDGE ? -ramp(fromTop) : fromBottom < EDGE ? ramp(fromBottom) : 0

    if (!speed.current || frame.current != null) return
    let last = performance.now()
    const step = (now: number): void => {
      const node = list.current
      if (!node || !speed.current) {
        frame.current = null
        return
      }
      // Clamped: a frame the browser skipped (a background tab, a slow paint) must not arrive as
      // one enormous jump that scrolls past everything.
      const dt = Math.min(now - last, 50) / 1000
      last = now
      node.scrollTop += speed.current * dt
      frame.current = requestAnimationFrame(step)
    }
    frame.current = requestAnimationFrame(step)
  }

  return { near, stop }
}
