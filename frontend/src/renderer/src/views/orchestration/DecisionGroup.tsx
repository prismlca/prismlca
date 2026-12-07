/**
 * A decision several products wait for, asked once: the question, what it affects and why it matters,
 * the products that wait, the answer, and whether the answer becomes a knowledge entry of the family
 * (then later products read it too) or settles only these products.
 */
import { useState } from 'react'

import type { DecisionGroup as Group } from './reviewApi'

interface Props {
  group: Group
  busy?: boolean
  onAnswer: (groupId: string, answer: string, saveAsKnowledge: boolean) => void
}

export default function DecisionGroup({ group: g, busy, onAnswer }: Props): JSX.Element {
  const [answer, setAnswer] = useState('')
  const [save, setSave] = useState(false)
  const n = g.product_count ?? g.products.length
  return (
    <li className="orch-decision" role="group" aria-label={`Decision ${g.group_id}`}>
      <div className="orch-decision-head">
        <b>{g.group_id}</b> {g.question}
        <span className="hint-sm">
          {' '}
          · {n} product{n === 1 ? '' : 's'} wait{n === 1 ? 's' : ''}
          {g.family ? ` · ${g.family}` : ''}
        </span>
      </div>
      {g.affects.length ? <div className="hint-sm">Affects: {g.affects.join('; ')}</div> : null}
      {g.consequences.length ? (
        <div className="hint-sm">Why it matters: {g.consequences.join('; ')}</div>
      ) : null}
      {g.info_needed.length ? (
        <div className="hint-sm">What would settle it: {g.info_needed.join('; ')}</div>
      ) : null}
      <div className="hint-sm">
        Waiting: {g.products.map((p) => p.name ?? p.key).join(', ')}
        {n > g.products.length ? ` and ${(n - g.products.length).toLocaleString('en')} more` : ''}
      </div>
      {g.options.length ? (
        <div className="orch-decision-options" role="group" aria-label={`Options for ${g.group_id}`}>
          {g.options.map((o) => (
            <button
              key={o}
              className={`btn sm${answer === o ? ' primary' : ''}`}
              onClick={() => setAnswer(o)}
            >
              {o}
            </button>
          ))}
        </div>
      ) : null}
      <textarea
        className="orch-input wide"
        aria-label={`Answer to ${g.group_id}`}
        placeholder="Your answer, with its basis where there is one"
        value={answer}
        maxLength={2000}
        onChange={(e) => setAnswer(e.target.value)}
      />
      <div className="orch-decision-foot">
        <label className="orch-toggle">
          <input
            type="checkbox"
            aria-label={`Save the answer to ${g.group_id} as knowledge`}
            checked={save}
            onChange={(e) => setSave(e.target.checked)}
          />
          Save as knowledge of the family
        </label>
        <span className="spacer" />
        <button
          className="btn sm primary"
          aria-label={`Answer ${g.group_id}`}
          disabled={busy || !answer.trim()}
          onClick={() => onAnswer(g.group_id, answer.trim(), save)}
        >
          Answer {n > 1 ? `for all ${n}` : ''}
        </button>
      </div>
    </li>
  )
}
