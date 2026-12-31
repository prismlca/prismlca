/**
 * One pilot of an opened family at the pilots' release: its model, light, own score and cost, its result beside the
 * family's reference values, its worker's summary, what you asked of it before, and, when you revise the family,
 * the field for what should change in it.
 */
import ClampText from './ClampText'
import { canRevise, type Choice, type Family } from './pilotDecisions'
import DoubtNotes from './DoubtNotes'
import ReferenceLines from './ReferenceLines'
import { resultText, type ProductScore } from './reviewApi'
import { MODEL_STATE_LABEL, TASK_STATE, usd } from './runApi'
import { LightChip } from './ScoreReasons'
import { ConcernsMark } from './WorkerConcerns'

interface Props {
  pilot: Family['pilots'][number]
  score: ProductScore | undefined
  choice: Choice
  onChoose: (c: Partial<Choice>) => void
  onOpen: (database: string, chatId: string) => void
}

export default function PilotRow({ pilot: t, score, choice: c, onChoose, onOpen }: Props): JSX.Element {
  const product = t.product ?? t.database ?? 'a product'
  const state = t.binding_state ? MODEL_STATE_LABEL[t.binding_state] : TASK_STATE[t.state]?.label
  const own = t.self_score ?? score?.self_score
  const text = t.summary ?? t.note
  return (
    <div className="orch-pilot" role="group" aria-label={`Pilot ${product}`}>
      <div className="orch-pilot-line">
        {t.database && t.chat_id ? (
          <button
            className="link-btn"
            aria-label={`Open the pilot ${product}`}
            title="Open the model and its chat"
            onClick={() => onOpen(t.database!, t.chat_id!)}
          >
            {product}
          </button>
        ) : (
          <span>{product}</span>
        )}
        {state ? <span className="orch-chip">{state}</span> : null}
        <span className="spacer" />
        {score?.light ? (
          <span className="orch-pilot-fig">
            Review <LightChip light={score.light} priority={score.priority} />
          </span>
        ) : null}
        {own != null ? (
          <span className="orch-pilot-fig">the worker&apos;s own score {own} of 100</span>
        ) : null}
        <ConcernsMark concerns={t.concerns ?? score?.concerns} product={product} />
        <span className="orch-pilot-fig">{usd(t.cost_usd)}</span>
      </div>
      {t.built?.per_quantity ? (
        <div className="hint-sm">
          Built: {resultText(t.built.per_quantity.value)} {t.built.lead_result?.unit ?? ''} per{' '}
          {t.built.per_quantity.basis}
        </div>
      ) : null}
      <DoubtNotes doubts={null} why={t.built?.quantity_doubt} />
      <ReferenceLines
        checks={(t.built?.checks as ProductScore['reference_check']) ?? score?.reference_check}
      />
      {t.revise?.revisions.map((r) => (
        <div key={r.at} className="orch-pilot-asked">
          {r.note ? `You asked: ${r.note}` : 'You had it brought up to date with changed knowledge entries.'}
        </div>
      ))}
      {text ? (
        <ClampText className="orch-pilot-summary" text={text} lines={2} what={`the summary of ${product}`} />
      ) : null}
      {c.action === 'revise' ? (
        <ReviseFields pilot={t} product={product} choice={c} onChoose={onChoose} />
      ) : null}
    </div>
  )
}

function ReviseFields({
  pilot: t,
  product,
  choice: c,
  onChoose
}: Pick<Props, 'pilot' | 'choice' | 'onChoose'> & { product: string }): JSX.Element {
  if (!canRevise(t))
    return <p className="hint-sm">Cannot be revised. {t.revise?.refused ?? 'Its model is not known.'}</p>
  const id = t.task_id
  return (
    <div className="orch-pilot-revise">
      {t.revise?.outdated ? (
        <label>
          <input
            type="checkbox"
            checked={!c.keepOutdated[id]}
            onChange={(e) => onChoose({ keepOutdated: { ...c.keepOutdated, [id]: !e.target.checked } })}
          />
          Bring {product} up to date: knowledge entries it uses have changed
        </label>
      ) : null}
      <label className="orch-fam-playbook">
        <span>What should change{t.revise?.outdated ? ' (optional)' : ''}</span>
        <textarea
          className="orch-input wide"
          aria-label={`What should change in ${product}`}
          placeholder="For example: the bottle is PET, not HDPE"
          value={c.notes[id] ?? ''}
          maxLength={2000}
          onChange={(e) => onChoose({ notes: { ...c.notes, [id]: e.target.value } })}
        />
      </label>
    </div>
  )
}
