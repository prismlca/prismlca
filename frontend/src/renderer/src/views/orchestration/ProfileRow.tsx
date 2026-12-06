/**
 * One field of the processing profile: a label around its control, with a hint below it.
 */
import type { ReactNode } from 'react'

/** One field: a label around its control, or — for several controls (`group`) — a named group, so each
 *  control keeps its own name instead of taking the row's. */
export function Row({
  label,
  hint,
  group = false,
  children
}: {
  label: string
  hint?: string
  group?: boolean
  children: ReactNode
}): JSX.Element {
  const body = (
    <>
      <span>{label}</span>
      <span className="orch-field-input">
        {children}
        {hint ? <span className="hint-sm">{hint}</span> : null}
      </span>
    </>
  )
  return group ? (
    <div className="orch-field" role="group" aria-label={label}>
      {body}
    </div>
  ) : (
    <label className="orch-field">{body}</label>
  )
}
