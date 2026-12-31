/**
 * What a worker wants the person who decides on its model to know: a small mark beside the worker's own score,
 * only where it named something, with the sentences one hover or keyboard focus away; and the same sentences
 * written out, with the points it left open, where a product is looked at on its own.
 */
import { useId, useLayoutEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'

import { CommentIcon } from '../../components/icons'
import type { WorkerWords } from './reviewApi'

const EDGE = 8

/** Closes the panel that is open: the pointer can rest on one mark while the keyboard is at another. */
let closeOther: (() => void) | null = null

function Sentences({ of }: { of: string[] }): JSX.Element {
  return (
    <ul>
      {of.map((s, i) => (
        <li key={i}>{s}</li>
      ))}
    </ul>
  )
}

/** The mark. A click is left to what it sits in: the row opens the product, where the sentences are written out. */
export function ConcernsMark({
  concerns,
  product
}: {
  concerns: string[] | null | undefined
  product: string
}): JSX.Element | null {
  const id = useId()
  const button = useRef<HTMLButtonElement>(null)
  const panel = useRef<HTMLDivElement>(null)
  const [open, setOpen] = useState(false)
  const [at, setAt] = useState<{ left: number; top: number } | null>(null)

  // Drawn over the page, not inside the table: the table scrolls and would cut the panel at its edge. A scroll
  // moves the mark away from under the panel, so it closes it.
  useLayoutEffect(() => {
    if (!open || !button.current || !panel.current) return
    const b = button.current.getBoundingClientRect()
    const { offsetWidth: w, offsetHeight: h } = panel.current
    const below = b.bottom + 6
    setAt({
      left: Math.max(EDGE, Math.min(b.left, window.innerWidth - w - EDGE)),
      top: below + h > window.innerHeight - EDGE ? Math.max(EDGE, b.top - h - 6) : below
    })
    const close = (): void => setOpen(false)
    const escape = (e: KeyboardEvent): void => {
      if (e.key !== 'Escape') return
      e.stopPropagation()
      close()
    }
    closeOther?.()
    closeOther = close
    window.addEventListener('scroll', close, true)
    window.addEventListener('keydown', escape, true)
    return () => {
      if (closeOther === close) closeOther = null
      window.removeEventListener('scroll', close, true)
      window.removeEventListener('keydown', escape, true)
    }
  }, [open])

  if (!concerns?.length) return null
  return (
    <>
      <button
        ref={button}
        type="button"
        className="orch-concerns-mark"
        aria-label={`${concerns.length === 1 ? 'A concern' : `${concerns.length} concerns`} of the worker about ${product}`}
        aria-describedby={id}
        onMouseEnter={() => setOpen(true)}
        onMouseLeave={() => setOpen(false)}
        onFocus={() => setOpen(true)}
        onBlur={() => setOpen(false)}
      >
        <CommentIcon />
      </button>
      <span id={id} hidden>
        {concerns.join(' ')}
      </span>
      {open
        ? createPortal(
            <div
              ref={panel}
              className="orch-concerns-panel"
              role="tooltip"
              style={at ?? { left: 0, top: 0, visibility: 'hidden' }}
            >
              <Sentences of={concerns} />
            </div>,
            document.body
          )
        : null}
    </>
  )
}

/** The concerns written out; for a model from before workers named any, its one sentence on the score. */
export function ConcernsText({ of }: { of: WorkerWords }): JSX.Element | null {
  if (of.concerns?.length)
    return (
      <div className="orch-review-summary orch-concerns" role="group" aria-label="The worker's concerns">
        <h5>The worker&apos;s concerns</h5>
        <Sentences of={of.concerns} />
      </div>
    )
  return of.self_reason ? (
    <div className="orch-review-summary">
      <h5>The worker&apos;s reason for its score</h5>
      <p className="orch-pilot-summary">{of.self_reason}</p>
    </div>
  ) : null
}

/** What the worker said to each concern about the model its own was copied from. One that holds is listed too,
 *  though the worker names it above in its own words: nothing ties the two together, so leaving it out could hide
 *  one the worker did not name. */
export function CopiedConcernsText({ of }: { of: WorkerWords }): JSX.Element | null {
  if (!of.copied_concerns?.length) return null
  return (
    <div
      className="orch-review-summary orch-concerns"
      role="group"
      aria-label="Concerns about the model it was copied from"
    >
      <h5>Concerns about the model it was copied from</h5>
      <Sentences
        of={of.copied_concerns.map(({ concern, result, reason }) =>
          result === 'unanswered'
            ? `${concern} The worker did not say whether it holds here.`
            : `${concern} ${result === 'settled' ? 'Settled here:' : 'Holds here too.'} ${reason}`.trim()
        )}
      />
    </div>
  )
}

export function OpenPoints({ of }: { of: WorkerWords }): JSX.Element | null {
  if (!of.open_points?.length) return null
  return (
    <div className="orch-review-summary orch-concerns" role="group" aria-label="Points the worker left open">
      <h5>Points the worker left open</h5>
      <Sentences of={of.open_points} />
    </div>
  )
}
