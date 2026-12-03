/**
 * When a chapter write or a "Write all" run ends, the chapter list is where its outcome stands — the
 * badges, a refusal, a question for the author. This opens that group and scrolls it into view, but
 * only while the author is looking at the report the write started on: not from a page they have moved
 * on to, and not on another report they switched to while it ran.
 */
import { useEffect, useRef } from 'react'

export default function useRevealChapters({
  writingChapters,
  active,
  base,
  open,
  elementId
}: {
  /** A chapter or a run is being written — a translation of the study texts is not one. */
  writingChapters: boolean
  /** The author is on this report's page, with the full-report tab showing. */
  active: boolean
  /** Which report is showing. */
  base: string
  open: () => void
  elementId: string
}): void {
  //: The report the running write started on, held until it ends — a switch in between must not move it.
  const startedOn = useRef<string | null>(writingChapters ? base : null)
  useEffect(() => {
    if (writingChapters) {
      if (startedOn.current === null) startedOn.current = base
      return
    }
    const origin = startedOn.current
    startedOn.current = null
    if (origin === null || origin !== base || !active) return
    open()
    // After the group has rendered open: one frame for React to commit, then the browser scrolls.
    window.requestAnimationFrame(() =>
      document.getElementById(elementId)?.scrollIntoView({ block: 'start', behavior: 'smooth' })
    )
  }, [writingChapters, active, base, open, elementId])
}
