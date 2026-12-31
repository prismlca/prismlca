/**
 * One delivered value a worker takes for wrong, and a person's judgement of it: wrong (with the right value, for
 * whoever corrects the list), right as delivered, or not sure. Used with the answer to a decision, where the
 * judgement goes with the answer, and in the list of the values in doubt, where it counts at once.
 */
import { useState } from 'react'

import type { ListedDoubt, Verdict } from './doubtsApi'

const CHOICES: Array<[Verdict, string]> = [
  ['wrong', 'Wrong'],
  ['right', 'Right as delivered'],
  ['suspected', 'Not sure']
]

interface Props {
  doubt: ListedDoubt
  /** null: not said yet. */
  verdict: Verdict | null
  busy?: boolean
  onJudge: (verdict: Verdict, rightValue: string) => void
}

export default function DoubtVerdict({ doubt: d, verdict, busy, onJudge }: Props): JSX.Element {
  const [right, setRight] = useState(d.right_value || d.likely)
  const name = d.name ?? d.key
  const what = `the ${d.field_words} of ${name}`
  return (
    <div className="orch-doubted" role="group" aria-label={`Delivered value ${d.id}`}>
      <div>
        <b>{name}</b>: {d.field_words} delivered as {d.delivered}, likely {d.likely}
      </div>
      <div className="hint-sm">
        {d.reason}
        {d.column ? ` In the list: column “${d.column}”${d.cell ? `, “${d.cell}”` : ''}.` : ''}
      </div>
      <div className="orch-decision-options">
        {CHOICES.map(([v, label]) => (
          <button
            key={v}
            className={`btn sm${verdict === v ? ' primary' : ''}`}
            aria-label={`${label}: ${what}`}
            aria-pressed={verdict === v}
            disabled={busy}
            onClick={() => verdict !== v && onJudge(v, v === 'wrong' ? right.trim() : '')}
          >
            {label}
          </button>
        ))}
        {verdict === 'wrong' ? (
          <label className="orch-doubted-right">
            Right value
            <input
              className="orch-input"
              aria-label={`Right value for ${what}`}
              value={right}
              maxLength={200}
              disabled={busy}
              onChange={(e) => setRight(e.target.value)}
              onBlur={() => onJudge('wrong', right.trim())}
            />
          </label>
        ) : null}
      </div>
    </div>
  )
}
