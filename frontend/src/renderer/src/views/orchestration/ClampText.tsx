/**
 * A long text cut to a few lines, with "Show all" under it when it does not fit: the pilot release shows a
 * worker's summary and a knowledge entry's statement this way, so a family with long texts stays one screen
 * tall until you ask for the rest.
 */
import { useLayoutEffect, useRef, useState } from 'react'

interface Props {
  text: string
  /** Lines shown while cut. */
  lines: number
  /** What the text is, for the button's name: "the summary of Shampoo Repair". */
  what: string
  className?: string
}

export default function ClampText({ text, lines, what, className }: Props): JSX.Element {
  const ref = useRef<HTMLDivElement>(null)
  const [full, setFull] = useState(false)
  const [over, setOver] = useState(false)

  // Whether the cut text hides anything: measured on screen, and again when the width changes.
  useLayoutEffect(() => {
    const el = ref.current
    if (!el || full) return
    const measure = (): void => setOver(el.scrollHeight > el.clientHeight + 1)
    measure()
    if (typeof ResizeObserver === 'undefined') return
    const watch = new ResizeObserver(measure)
    watch.observe(el)
    return () => watch.disconnect()
  }, [text, full, lines])

  return (
    <div className={className}>
      <div
        ref={ref}
        className={`orch-clamp${full ? '' : ' cut'}`}
        style={full ? undefined : { WebkitLineClamp: lines }}
      >
        {text}
      </div>
      {over || full ? (
        <button
          className="link-btn orch-quiet-link"
          aria-expanded={full}
          aria-label={`${full ? 'Show less of' : 'Show all of'} ${what}`}
          onClick={() => setFull(!full)}
        >
          {full ? 'Show less' : 'Show all'}
        </button>
      ) : null}
    </div>
  )
}
