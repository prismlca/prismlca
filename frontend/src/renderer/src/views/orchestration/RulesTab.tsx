/**
 * The portfolio's fixed rules: skills of your own (Settings → AI → Skills) whose text is frozen into
 * the portfolio when you choose them, and short rules that belong to this portfolio alone. Each change
 * is a new revision, and makes the models built on the earlier rules outdated (asked first). A frozen skill that you have edited since keeps its old text here until you take
 * the new one — a portfolio half modelled under one rule and half under another is not consistent.
 */
import { useEffect, useState } from 'react'

import { AddIcon, TrashIcon } from '../../components/icons'
import { api } from '../../lib/api'
import ConfirmDialog, { type ConfirmSpec } from '../ConfirmDialog'
import { localTime, orch, type RulesState } from './api'
import { outdateQuestion } from './outdateQuestion'

interface Skill {
  id: string
  name: string
  description?: string
  builtin?: boolean
}

const STATE_NOTE: Record<string, string> = {
  same: '',
  changed: 'edited since it was frozen',
  gone: 'deleted in Settings; the frozen text stays'
}

export default function RulesTab({
  portfolioId,
  onWritten
}: {
  portfolioId: string
  /** The rules were changed: a contradiction with one of them may be over. */
  onWritten?: () => void
}): JSX.Element {
  const [state, setState] = useState<RulesState | null>(null)
  const [skills, setSkills] = useState<Skill[]>([])
  const [lines, setLines] = useState<{ id?: string; text: string }[]>([])
  const [error, setError] = useState<string | null>(null)
  const [question, setQuestion] = useState<ConfirmSpec | null>(null)

  const load = async (): Promise<void> => {
    try {
      const s = await orch.rules(portfolioId)
      setState(s)
      setLines(s.rules)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
    }
  }

  useEffect(() => {
    void load()
    void api<{ skills: Skill[] }>('GET', '/api/v1/ai/skills?audience=all')
      .then((r) => setSkills(r.skills.filter((s) => !s.builtin)))
      .catch(() => undefined)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [portfolioId])

  const write = async (
    skillIds: string[],
    rules: { id?: string; text: string }[],
    refresh = false,
    confirm = false
  ): Promise<void> => {
    try {
      await orch.writeRules(
        portfolioId,
        skillIds,
        rules.filter((r) => r.text.trim()),
        refresh,
        confirm
      )
      setError(null)
      onWritten?.()
      await load()
    } catch (e) {
      // A change that leaves models behind waits for the person's answer; Cancel puts the stored rules back.
      const ask = confirm
        ? null
        : outdateQuestion(
            e,
            () => void write(skillIds, rules, refresh, true),
            () => void load()
          )
      if (ask) setQuestion(ask)
      else setError(e instanceof Error ? e.message : String(e))
    }
  }

  if (!state) return <p className="empty">{error ?? 'Loading…'}</p>

  const frozen = new Map(state.skills.map((s) => [s.id, s]))
  const chosen = state.skills.map((s) => s.id)
  const changed = state.skills.filter((s) => s.state === 'changed')
  // Frozen skills that are gone from Settings still show, so their place in the rules stays visible.
  const listed: Skill[] = [...skills, ...state.skills.filter((s) => !skills.some((x) => x.id === s.id))]

  return (
    <div className="orch-rules">
      {state.rev ? (
        <p className="orch-rev">
          Revision {state.rev}
          {state.history[0] ? ` · ${localTime(state.history[0].created_at)}` : ''}
        </p>
      ) : null}
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}
      {changed.length ? (
        <div className="wb-note orch-note-row">
          <span>
            {changed.map((s) => s.name).join(', ')} {changed.length === 1 ? 'was' : 'were'} edited since{' '}
            {changed.length === 1 ? 'it was' : 'they were'} frozen; this portfolio keeps the frozen text until
            you take the new one.
          </span>
          <button className="btn sm" onClick={() => void write(chosen, lines, true)}>
            Take the new text
          </button>
        </div>
      ) : null}

      <section className="orch-form-card">
        <h4>Skills</h4>
        {listed.length ? (
          <ul className="orch-skill-list">
            {listed.map((s) => {
              const f = frozen.get(s.id)
              return (
                <li key={s.id}>
                  <label className="orch-toggle">
                    <input
                      type="checkbox"
                      checked={!!f}
                      onChange={(e) =>
                        void write(
                          e.target.checked ? [...chosen, s.id] : chosen.filter((id) => id !== s.id),
                          lines
                        )
                      }
                    />
                    {s.name}
                  </label>
                  {f && STATE_NOTE[f.state] ? (
                    <span className={`orch-chip ${f.state}`}>{STATE_NOTE[f.state]}</span>
                  ) : null}
                  {s.description ? <span className="hint-sm"> {s.description}</span> : null}
                </li>
              )
            })}
          </ul>
        ) : (
          <p className="hint-sm">
            No skills of your own yet. Write one under Settings → AI → Skills: house rules that hold for every
            product, such as which materials or datasets to use.
          </p>
        )}
      </section>
      <section className="orch-form-card">
        <h4>Rules of this portfolio</h4>
        <ol className="orch-rule-lines">
          {lines.map((r, i) => (
            <li key={r.id ?? `new-${i}`}>
              <span className="orch-rule-id">{r.id ?? 'new'}</span>
              <textarea
                className="orch-input wide"
                aria-label={`Rule ${r.id ?? i + 1}`}
                rows={1}
                maxLength={2000}
                value={r.text}
                onChange={(e) =>
                  setLines(lines.map((x, j) => (j === i ? { ...x, text: e.target.value } : x)))
                }
                onBlur={() => void write(chosen, lines)}
              />
              <button
                className="act-icon danger"
                aria-label={`Remove rule ${r.id ?? i + 1}`}
                onClick={() => {
                  const next = lines.filter((_, j) => j !== i)
                  setLines(next)
                  void write(chosen, next)
                }}
              >
                <TrashIcon />
              </button>
            </li>
          ))}
        </ol>
        <button className="btn sm ico-label" onClick={() => setLines([...lines, { text: '' }])}>
          <AddIcon /> Rule
        </button>
        <p className="hint-sm">
          One rule per line, such as “Electricity: German consumption mix” or “Caps are polypropylene unless
          the data says otherwise”. A rule keeps its number when others are removed.
        </p>
      </section>
      {question ? <ConfirmDialog spec={question} onClose={() => setQuestion(null)} /> : null}
    </div>
  )
}
