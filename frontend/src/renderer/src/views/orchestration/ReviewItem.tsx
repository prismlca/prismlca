/**
 * One product in the review queue: its light and priority, the result of the lead indicator, the worker's
 * own score, concerns and summary, why it got its priority (on request), what changed since a run built it when it went
 * back to review without one, and what a person can do with it — open the model with the worker's chat, accept
 * it, send an outdated one back to review where that needs no run (else what keeps it), or, for one the checks
 * gave up on, where to go next.
 */
import { useState } from 'react'

import PilotChip from './PilotChip'
import { MODEL_STATE_LABEL } from './runApi'
import { resultText, type AfterBuild, type ReviewItem as Item } from './reviewApi'
import DoubtNotes from './DoubtNotes'
import ReferenceLines from './ReferenceLines'
import ScoreReasons, { LightChip } from './ScoreReasons'
import { ConcernsMark, ConcernsText, CopiedConcernsText, OpenPoints } from './WorkerConcerns'

/** That no run built the model as it is, and what changed since one did. */
export function AfterBuildLine({ after }: { after: AfterBuild }): JSX.Element {
  return (
    <div className="hint-sm orch-after-build">
      Back without a run: {after.changes.join('; ')}. Its last AI review saw the model before.
    </div>
  )
}

/** What a person can do with a product the checks gave up on: there is no accepting it as it is. */
function AttentionLine({ item }: { item: Item }): JSX.Element {
  return (
    <div className="hint-sm orch-attention-line">
      The checks gave up on it, so it cannot be accepted as it stands.{' '}
      {item.model && item.chat_id ? 'Open shows its model and the worker’s chat, where it stopped. ' : ''}
      To try again, select it on the Products tab and build it in a new run.
    </div>
  )
}

interface Props {
  item: Item
  /** Accept is offered for a model that waits for review. */
  onAccept?: (bindingId: string) => void
  /** "Back to review" is offered for an outdated model. */
  onBack?: (bindingId: string) => void
  /** Ticked for "Accept selected". */
  checked?: boolean
  onCheck?: (on: boolean) => void
  onOpen: (database: string, chatId: string) => void
  busy?: boolean
}

export default function ReviewItem({
  item: e,
  onAccept,
  onBack,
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
        <PilotChip pilot={e.pilot} />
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
        ) : e.sampled === 'best_seller' ? (
          <span className="orch-chip" title="The best seller of its family, by the sales figures of the list">
            best seller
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
        <ConcernsMark concerns={e.concerns} product={name} />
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
            className="btn sm orch-accept"
            aria-label={`Accept ${name}`}
            disabled={busy}
            onClick={() => onAccept(e.binding_id!)}
          >
            Accept
          </button>
        ) : null}
        {onBack && e.state === 'stale' && e.binding_id && !e.needs_run?.length && !e.held_by_run ? (
          <button
            className="btn sm"
            aria-label={`Send ${name} back to review`}
            title="Calculate it again as it is, without a run, if only its indicators changed or it was edited outside a run"
            disabled={busy}
            onClick={() => onBack(e.binding_id!)}
          >
            Back to review
          </button>
        ) : null}
      </div>
      <ReferenceLines checks={e.reference_check} />
      <DoubtNotes doubts={e.doubts} why={e.quantity_doubt} />
      {e.stale_reason ? <div className="hint-sm">{e.stale_reason}</div> : null}
      {e.state === 'stale' && e.family_behind ? (
        <div className="hint-sm">
          Its name or category changed since its family “{e.family}” was set. Check the family on the Products
          tab before its model is updated.
        </div>
      ) : null}
      {e.state === 'stale' && e.needs_run?.length ? (
        <div className="hint-sm">Only a new run brings it back to review: {e.needs_run.join('; ')}.</div>
      ) : e.state === 'stale' && e.held_by_run ? (
        <div className="hint-sm">
          A run that has not ended holds it: it can go back to review once that run finishes or is cancelled
          on the Runs tab.
        </div>
      ) : null}
      {e.kind === 'attention' ? <AttentionLine item={e} /> : null}
      {e.after_build && e.state !== 'stale' ? <AfterBuildLine after={e.after_build} /> : null}
      {e.kind !== 'published' && (e.note || e.summary) ? (
        <div className="orch-pilot-summary">{e.note ?? e.summary}</div>
      ) : null}
      {open ? (
        <div className="orch-review-more">
          <ConcernsText of={e} />
          <CopiedConcernsText of={e} />
          <ScoreReasons reasons={e.reasons} />
          {e.summary && e.kind === 'published' ? (
            <div className="orch-review-summary">
              <h5>The worker&apos;s summary, in its own words</h5>
              <p className="orch-pilot-summary">{e.summary}</p>
            </div>
          ) : null}
          <OpenPoints of={e} />
        </div>
      ) : null}
    </li>
  )
}
