/**
 * The contradictions in the knowledge base that models' re-checks named and nobody has resolved yet: both sides as
 * they read now, and the models that could not follow them together, each with its reason. The person corrects or
 * withdraws an entry, changes the profile or the rule, or says that both hold and how they go together. Until then
 * the models that named it are not asked about that entry again, so nothing is paid twice.
 */
import { useState } from 'react'

import ClampText from './ClampText'
import { knowledgeApi, readableText, type ConflictSide, type KnowledgeConflict } from './knowledgeApi'

interface Props {
  portfolioId: string
  conflicts: KnowledgeConflict[]
  /** Open an entry, to correct or withdraw it. */
  onOpen: (id: string) => void
  onOpenProfile?: () => void
  onGoToChat: (database: string, chatId: string) => void
  onSettled: () => void
}

const isEntry = (s: ConflictSide): boolean => s.version !== undefined
const isProfile = (s: ConflictSide): boolean => s.name.startsWith('profile')
const capital = (s: string): string => s.charAt(0).toUpperCase() + s.slice(1)
const models = (n: number): string => `${n} model${n === 1 ? '' : 's'}`

/** A setting's value as words: a text as it is, a list or a group of settings by its parts. */
function said(value: unknown): string {
  if (value === null || value === undefined || value === '') return '(not set)'
  if (Array.isArray(value)) return value.map(said).join(', ')
  if (typeof value === 'object')
    return Object.entries(value)
      .map(([k, v]) => `${k.replace(/_/g, ' ')}: ${said(v)}`)
      .join(', ')
  return String(value)
}

/** What one side says, cut to two lines: the reasons above it tell what the contradiction is about. */
function Side({ side: s, onOpen }: { side: ConflictSide; onOpen: (id: string) => void }): JSX.Element {
  if (!isEntry(s))
    return (
      <div>
        <b>{capital(s.label)}</b>: {said(s.value)}
      </div>
    )
  return (
    <div>
      <button className="link-btn" aria-label={`Open ${s.name} to resolve it`} onClick={() => onOpen(s.name)}>
        {s.name}
      </button>{' '}
      <b>{s.topic}</b>
      <ClampText
        text={readableText(s.statement ?? '', s.datasets)}
        lines={2}
        what={`the statement of ${s.name}`}
      />
    </div>
  )
}

function Conflict({
  conflict: c,
  portfolioId,
  ...p
}: { conflict: KnowledgeConflict } & Omit<Props, 'conflicts'>): JSX.Element {
  const [note, setNote] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const name = `${c.entry.label} and ${c.other.label}`

  const settle = async (): Promise<void> => {
    if (!note?.trim()) return setError('Say how the two go together: the AI workers read it with the entry.')
    try {
      await knowledgeApi.settle(portfolioId, c.entry.name, c.other.name, note.trim())
      p.onSettled()
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  return (
    <li className="orch-decision" role="group" aria-label={`Contradiction between ${name}`}>
      <div className="orch-decision-head">
        <b>
          {c.entry.label} ↔ {c.other.label}
        </b>
        <span className="hint-sm"> · {models(c.model_count)} could not follow both</span>
      </div>
      <ul className="orch-knowledge-models">
        {c.models.map((m) => (
          <li key={m.binding_id}>
            {m.chat_id ? (
              <button
                className="link-btn"
                aria-label={`Open the model ${m.database}`}
                onClick={() => p.onGoToChat(m.database, m.chat_id!)}
              >
                {m.product_name ?? m.database}
              </button>
            ) : (
              (m.product_name ?? m.database)
            )}
            , on {m.entry}
            {m.reason ? `: ${m.reason}` : ''}
          </li>
        ))}
      </ul>
      {c.model_count > c.models.length ? (
        <div className="hint-sm">and {(c.model_count - c.models.length).toLocaleString('en')} more</div>
      ) : null}
      <Side side={c.entry} onOpen={p.onOpen} />
      <Side side={c.other} onOpen={p.onOpen} />
      {c.note ? <div className="hint-sm">Named again in spite of your note: {c.note}</div> : null}
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}
      {note === null ? (
        <div className="orch-decision-foot">
          {isProfile(c.other) && p.onOpenProfile ? (
            <button className="btn sm" onClick={p.onOpenProfile}>
              Open the profile
            </button>
          ) : null}
          <button className="btn sm" aria-label={`Both hold: ${name}`} onClick={() => setNote('')}>
            Both hold…
          </button>
        </div>
      ) : (
        <>
          <textarea
            className="orch-input wide"
            aria-label={`How ${name} go together`}
            placeholder="How they go together, for example: K-0005 for refill pouches, K-0009 for everything else"
            value={note}
            maxLength={1000}
            onChange={(e) => setNote(e.target.value)}
          />
          <p className="hint-sm">
            {c.model_count === 1 ? 'The model gets' : 'The models get'} the entry again at the next check
            against newer knowledge, with your note. The entries stay as they are.
          </p>
          <div className="orch-decision-foot">
            <button className="btn sm primary" onClick={() => void settle()}>
              Save note
            </button>
            <button className="btn sm" onClick={() => setNote(null)}>
              Cancel
            </button>
          </div>
        </>
      )}
    </li>
  )
}

export default function KnowledgeConflicts({ conflicts, ...p }: Props): JSX.Element | null {
  if (!conflicts.length) return null
  return (
    <section className="orch-conflicts" role="region" aria-label="Contradictions">
      <h5>Contradictions ({conflicts.length})</h5>
      <p className="hint-sm">
        Checks against newer knowledge found entries that models could not follow together. Correct or
        withdraw one of them, change the profile or the rule, or say that both hold. Until then these models
        are not asked about the entry again.
      </p>
      <ul className="orch-decisions">
        {conflicts.map((c) => (
          <Conflict key={`${c.entry.name}|${c.other.name}`} conflict={c} {...p} />
        ))}
      </ul>
    </section>
  )
}
