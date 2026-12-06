/**
 * One product in the review queue: its light and priority, the result of the lead indicator, the worker's
 * own score and summary, why it got its priority (on request), and what a person can do with it — open the
 * model with the worker's chat, or accept it.
 */
import { useState } from 'react'

import { MODEL_STATE_LABEL } from './runApi'
import { resultText, type ReviewItem as Item } from './reviewApi'
import ScoreReasons, { LightChip } from './ScoreReasons'

interface Props {
  item: Item
  /** Accept is offered for a model that waits for review. */
  onAccept?: (bindingId: string) => void
  /** Ticked for "Accept selected". */
  checked?: boolean
  onCheck?: (on: boolean) => void
  onOpen: (database: string, chatId: string) => void
  busy?: boolean
}

export default function ReviewItem({
  item: e,
  onAccept,
  checked,
  onCheck,
  onOpen,
  busy
}: Props): JSX.Element {
  const [open, setOpen] = useState(false)
  const name = e.name ?? e.key
  const waiting = e.kind === 'published' && e.state === 'needs_review' && !!e.binding_id
  const lead = e.lead_result
  return (
    <li className={`orch-review-item${open ? ' open' : ''}`} aria-label={`Review ${name}`}>
      <div className="orch-review-row">
        {onCheck && waiting ? (
          <input
            type="checkbox"
            aria-label={`Select ${name} for accepting`}
            checked={!!checked}
            onChange={(ev) => onCheck(ev.target.checked)}
          />
        ) : null}
        <LightChip light={e.light} priority={e.priority} />
        <button
          className="link-btn orch-review-name"
          aria-label={`Why ${name} has its priority`}
          aria-expanded={open}
          onClick={() => setOpen(!open)}
        >
          {name}
        </button>
        {e.family ? <span className="hint-sm">{e.family}</span> : null}
        {e.confident_but_odd ? (
          <span className="orch-chip warn" title="The worker trusted this model; the signals do not">
            confident but odd
          </span>
        ) : null}
        {e.sampled === 'drawn' ? (
          <span className="orch-chip" title="Drawn at random from its family, to see whether green holds">
            sample
          </span>
        ) : e.sampled === 'doubted' ? (
          <span className="orch-chip" title="Green, but the worker gave it a low score of its own">
            doubted
          </span>
        ) : null}
        {e.state && e.kind === 'published' && e.state !== 'needs_review' ? (
          <span className={`orch-model ${e.state}`}>{MODEL_STATE_LABEL[e.state] ?? e.state}</span>
        ) : null}
        <span className="spacer" />
        {lead ? (
          <span className="orch-num" title="The lead indicator's result for the model's reference">
            {resultText(lead.score)} {lead.unit}
          </span>
        ) : null}
        {e.self_score != null ? (
          <span className="hint-sm" title={e.self_reason ?? undefined}>
            own score {e.self_score}
          </span>
        ) : null}
        {e.model && e.chat_id ? (
          <button
            className="btn sm"
            aria-label={`Open the model ${name}`}
            onClick={() => onOpen(e.model!, e.chat_id!)}
          >
            Open
          </button>
        ) : null}
        {waiting && onAccept ? (
          <button
            className="btn sm primary"
            aria-label={`Accept ${name}`}
            disabled={busy}
            onClick={() => onAccept(e.binding_id!)}
          >
            Accept
          </button>
        ) : null}
      </div>
      {e.canary_check ? (
        <div className={`orch-canary-line ${e.canary_check.state}`}>Canary: {e.canary_check.detail}</div>
      ) : null}
      {e.stale_reason ? <div className="hint-sm">{e.stale_reason}</div> : null}
      {e.kind !== 'published' && (e.note || e.summary) ? (
        <div className="orch-pilot-summary">{e.note ?? e.summary}</div>
      ) : null}
      {open ? (
        <div className="orch-review-more">
          <ScoreReasons reasons={e.reasons} />
          {e.summary && e.kind === 'published' ? <p className="orch-pilot-summary">{e.summary}</p> : null}
          {e.self_reason ? (
            <p className="hint-sm">The worker&apos;s reason for its score: {e.self_reason}</p>
          ) : null}
        </div>
      ) : null}
    </li>
  )
}
