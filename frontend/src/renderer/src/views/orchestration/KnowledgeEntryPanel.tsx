/**
 * One knowledge entry: what it says and rests on, every version with the reason it changed, and the models
 * that used it. Correcting it names the version read (the backend refuses a stale one) and a reason; the
 * answer lists the models built on an older version — those already ready for review or accepted are
 * outdated from then on, and each opens with its chat. Withdrawing works the same way.
 */
import { useEffect, useRef, useState } from 'react'

import { localTime } from './api'
import EntryFamilies from './EntryFamilies'
import EntryObjection from './EntryObjection'
import { MODEL_STATE_LABEL } from './runApi'
import { filterString, type WorkOrderSeed } from './workOrderApi'
import {
  isRefused,
  knowledgeApi,
  readableText,
  scopeText,
  valueText,
  type KnowledgeDetail,
  type UsingModel
} from './knowledgeApi'

interface Props {
  id: string
  onChanged: () => void
  onClose: () => void
  onGoToChat: (database: string, chatId: string) => void
  /** Start a work order over the models that used the entry, to bring them in line with it. */
  onWorkOrder?: (seed: WorkOrderSeed) => void
}

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

/** A work order over every model that applied the entry, saying in words what it now holds. */
function followUp(entry: KnowledgeDetail): WorkOrderSeed {
  const value = valueText(entry)
  return {
    title: `${entry.topic} (${entry.id} v${entry.version})`,
    selection: `uses_knowledge(${filterString(entry.id)})`,
    intent:
      entry.state === 'withdrawn'
        ? `Knowledge entry ${entry.id} (${entry.topic}) was withdrawn: it no longer holds. ` +
          'Remove what the models took from it.'
        : `Knowledge entry ${entry.id} (${entry.topic}) now reads: ${entry.statement}` +
          (value ? ` Value: ${entry.key ? `${entry.key} = ` : ''}${value}.` : '') +
          ' Bring every model in line with it.'
  }
}

function Models({ models, onGoToChat }: { models: UsingModel[]; onGoToChat: Props['onGoToChat'] }) {
  if (!models.length) return <p className="hint-sm">No model has used it yet.</p>
  return (
    <ul className="orch-knowledge-models">
      {models.map((m) => (
        <li key={m.binding_id}>
          {m.chat_id ? (
            <button
              className="link-btn"
              aria-label={`Open the model ${m.database}`}
              onClick={() => onGoToChat(m.database, m.chat_id!)}
            >
              {m.database}
            </button>
          ) : (
            m.database
          )}{' '}
          <span className="hint-sm">
            v{m.version}
            {m.inherited ? ', came with its copy' : ''}
          </span>
          {MODEL_STATE_LABEL[m.state] ? (
            <span className="orch-chip">{MODEL_STATE_LABEL[m.state]}</span>
          ) : null}
        </li>
      ))}
    </ul>
  )
}

export default function KnowledgeEntryPanel({
  id,
  onChanged,
  onClose,
  onGoToChat,
  onWorkOrder
}: Props): JSX.Element {
  const [entry, setEntry] = useState<KnowledgeDetail | null>(null)
  const [mode, setMode] = useState<'correct' | 'withdraw' | null>(null)
  const [draft, setDraft] = useState({
    topic: '',
    statement: '',
    value: '',
    unit: '',
    basis: '',
    estimated: true
  })
  const [reason, setReason] = useState('')
  const [affected, setAffected] = useState<UsingModel[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  // The entry shown is the one asked for last: an answer for an entry opened before is dropped.
  const asked = useRef(id)
  const load = async (): Promise<void> => {
    try {
      const e = await knowledgeApi.detail(id)
      if (asked.current !== id || e.id !== id) return
      setEntry(e)
      setDraft({
        topic: e.topic ?? '',
        statement: e.statement ?? '',
        value: e.value == null ? '' : String(e.value),
        unit: e.unit ?? '',
        basis: e.basis ?? '',
        estimated: e.estimated !== false
      })
    } catch (e) {
      setError(message(e))
    }
  }

  useEffect(() => {
    asked.current = id
    setEntry(null)
    setMode(null)
    setAffected(null)
    setError(null)
    void load()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [id])

  if (!entry || entry.id !== id) return <p className="empty">{error ?? 'Loading…'}</p>

  const submit = async (): Promise<void> => {
    if (!reason.trim()) return setError('Say why, in a sentence: it goes with the entry’s history.')
    try {
      // The entry and version read, never another the panel has switched to meanwhile.
      const out =
        mode === 'withdraw'
          ? await knowledgeApi.withdraw(entry.id, entry.version, reason.trim())
          : await knowledgeApi.replace(
              entry.id,
              entry.version,
              {
                topic: draft.topic,
                statement: draft.statement,
                value: draft.value.trim() === '' ? null : Number(draft.value),
                unit: draft.unit,
                basis: draft.basis,
                estimated: draft.estimated
              },
              reason.trim()
            )
      onChanged()
      if (asked.current !== entry.id) return
      if (isRefused(out)) return setError(out.refused)
      setAffected(out.affected)
      setMode(null)
      setReason('')
      setError(null)
      await load()
    } catch (e) {
      setError(message(e))
    }
  }

  return (
    <section className="orch-knowledge-entry" role="region" aria-label={`Knowledge entry ${id}`}>
      <div className="orch-knowledge-entry-head">
        <b>
          {entry.id} · v{entry.version}
        </b>
        <span className="orch-knowledge-topic">{entry.topic}</span>
        {entry.state === 'withdrawn' ? <span className="orch-chip">Withdrawn</span> : null}
        <span className="spacer" />
        <button className="link-btn" aria-label="Close the entry" onClick={onClose}>
          Close
        </button>
      </div>
      <p>{readableText(entry.statement, entry.datasets)}</p>
      {entry.objection ? <EntryObjection id={entry.id} objection={entry.objection} /> : null}
      <dl className="orch-knowledge-facts">
        {valueText(entry) ? (
          <>
            <dt>Value</dt>
            <dd>
              {entry.key ? <code>{entry.key}</code> : null} {valueText(entry)}
            </dd>
          </>
        ) : null}
        {entry.families.by_worker ? (
          entry.scope.family ? (
            <>
              <dt>Written in</dt>
              <dd>{scopeText(entry.scope)}</dd>
            </>
          ) : null
        ) : (
          <>
            <dt>Holds for</dt>
            <dd>{scopeText(entry.scope)}</dd>
          </>
        )}
        <dt>Basis</dt>
        <dd>
          {readableText(entry.basis ?? '', entry.datasets)}{' '}
          {entry.estimated ? <span className="orch-chip">Estimate</span> : null}
        </dd>
        <dt>Written by</dt>
        <dd>{entry.author.label ?? entry.author.kind ?? ''}</dd>
      </dl>
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}
      {entry.state === 'active' && !mode ? (
        <div className="orch-knowledge-actions">
          <button className="btn sm" aria-label="Correct the entry" onClick={() => setMode('correct')}>
            Correct…
          </button>
          <button className="btn sm" aria-label="Withdraw the entry" onClick={() => setMode('withdraw')}>
            Withdraw…
          </button>
        </div>
      ) : null}
      {mode === 'correct' ? (
        <div className="orch-knowledge-form">
          <label className="orch-field">
            <span>Topic</span>
            <input
              className="orch-input wide"
              aria-label="Corrected topic"
              value={draft.topic}
              onChange={(e) => setDraft({ ...draft, topic: e.target.value })}
            />
          </label>
          <label className="orch-field">
            <span>Statement</span>
            <textarea
              className="orch-input wide"
              aria-label="Corrected statement"
              value={draft.statement}
              onChange={(e) => setDraft({ ...draft, statement: e.target.value })}
            />
          </label>
          {entry.key ? (
            <label className="orch-field">
              <span>Value</span>
              <span className="orch-field-input">
                <input
                  className="orch-input num"
                  aria-label="Corrected value"
                  value={draft.value}
                  onChange={(e) => setDraft({ ...draft, value: e.target.value })}
                />
                <input
                  className="orch-input"
                  aria-label="Corrected unit"
                  value={draft.unit}
                  onChange={(e) => setDraft({ ...draft, unit: e.target.value })}
                />
              </span>
            </label>
          ) : null}
          <label className="orch-field">
            <span>Basis</span>
            <input
              className="orch-input wide"
              aria-label="Corrected basis"
              value={draft.basis}
              onChange={(e) => setDraft({ ...draft, basis: e.target.value })}
            />
          </label>
          <label className="orch-toggle">
            <input
              type="checkbox"
              checked={draft.estimated}
              onChange={(e) => setDraft({ ...draft, estimated: e.target.checked })}
            />{' '}
            An estimate
          </label>
        </div>
      ) : null}
      {mode ? (
        <div className="orch-knowledge-form">
          <label className="orch-field">
            <span>Why</span>
            <input
              className="orch-input wide"
              aria-label={mode === 'withdraw' ? 'Why it no longer holds' : 'Why it was wrong'}
              value={reason}
              onChange={(e) => setReason(e.target.value)}
            />
          </label>
          <p className="hint-sm">
            Models ready for review or accepted that used it become outdated, and the list below names them.
          </p>
          <div className="orch-knowledge-actions">
            <button className="btn sm primary" onClick={() => void submit()}>
              {mode === 'withdraw' ? 'Withdraw entry' : 'Save correction'}
            </button>
            <button className="btn sm" onClick={() => setMode(null)}>
              Cancel
            </button>
          </div>
        </div>
      ) : null}
      {affected ? (
        <div className="wb-note" role="status" aria-label="Models affected">
          {affected.length
            ? `${affected.length} model${affected.length === 1 ? '' : 's'} used an earlier version:`
            : 'No model used an earlier version.'}
          <Models models={affected} onGoToChat={onGoToChat} />
        </div>
      ) : null}
      <EntryFamilies
        entry={entry}
        onChanged={(families) => {
          setEntry({ ...entry, families })
          onChanged()
        }}
        onError={setError}
      />
      <h5>Models that used it</h5>
      <Models models={entry.models} onGoToChat={onGoToChat} />
      {onWorkOrder && entry.models.length ? (
        <button
          className="btn sm"
          aria-label={`New work order for the models that used ${entry.id}`}
          onClick={() => onWorkOrder(followUp(entry))}
        >
          New work order for these models
        </button>
      ) : null}
      <h5>History</h5>
      <ol className="orch-knowledge-history">
        {entry.history.map((h) => (
          <li key={h.version}>
            v{h.version} · {localTime(h.created_at)}
            {h.reason ? ` · ${h.reason}` : ' · written'}
          </li>
        ))}
      </ol>
    </section>
  )
}
