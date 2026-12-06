/**
 * The pilots' release: a run that built its pilots first waits here until you have looked at them. Each
 * family shows its pilots — model, cost, how sure the worker was and what it says it did — and the
 * knowledge entries they wrote, which every follower of the family will read. You release a family (its
 * followers start, as copies of or beside the closest pilot, as the profile says) or leave it out (its
 * followers are cancelled), and may give the followers a playbook: a few lines of what to do alike. The
 * forecast says what the followers are expected to cost, from what the pilots cost.
 */
import { useEffect, useState } from 'react'

import type { PilotSummary, ReleaseDecision, RunForecast } from '../../../../shared/orchestration'
import { MODEL_STATE_LABEL, TASK_STATE, usd } from './runApi'
import { scopeText, valueText } from './knowledgeApi'

interface Props {
  runId: string
  /** The run record's last change: the pilots are read again when it moves. */
  updatedAt: string
  busy: boolean
  /** Another run works: this one cannot go on now. */
  blocked: boolean
  onOpen: (database: string, chatId: string) => void
  onRelease: (decisions: ReleaseDecision[]) => void
}

type Choice = { release: boolean; playbook: string }
const familyName = (f: string | null): string => f ?? 'Products without a family'
const keyOf = (f: string | null): string => f ?? ''

function ForecastLine({ forecast }: { forecast: RunForecast }): JSX.Element {
  return (
    <div className="orch-pilot-forecast" role="status" aria-label="Followers forecast">
      <b>Followers:</b> {forecast.expectedUsd !== null ? `about ${usd(forecast.expectedUsd)}, ` : ''}
      at most {usd(forecast.worstUsd)}
      {forecast.leftUsd !== null ? ` · ${usd(forecast.leftUsd)} of the budget left` : ''}
      <div className="hint-sm">{forecast.basis}</div>
    </div>
  )
}

export default function PilotRelease(p: Props): JSX.Element | null {
  const [view, setView] = useState<{ summary: PilotSummary; forecast: RunForecast } | null>(null)
  const [choice, setChoice] = useState<Record<string, Choice>>({})
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    void window.prism.orchestration.runPilots(p.runId).then((out) => {
      if (!live) return
      if ('error' in out) return setError(out.error)
      setError(null)
      setView(out)
    })
    return () => {
      live = false
    }
  }, [p.runId, p.updatedAt])

  if (error) return <div className="wb-error">{error}</div>
  if (!view) return null
  const waiting = view.summary.families.filter((f) => !f.released)
  if (!view.summary.waiting_for_release || !waiting.length) return null

  const chosen = (f: string | null): Choice => choice[keyOf(f)] ?? { release: true, playbook: '' }
  const set = (f: string | null, c: Partial<Choice>): void =>
    setChoice({ ...choice, [keyOf(f)]: { ...chosen(f), ...c } })
  const decisions: ReleaseDecision[] = waiting.map((f) => ({
    family: f.family,
    release: chosen(f.family).release,
    playbook: chosen(f.family).playbook.trim()
  }))
  const released = decisions.filter((d) => d.release).length

  return (
    <section className="orch-board-section orch-pilots" role="region" aria-label="Pilot release">
      <h4>Pilots built: release their families</h4>
      <p className="hint-sm">
        Look at each family&apos;s pilots and the knowledge they wrote: every follower of a released family
        reads it and starts from the closest pilot. A family you leave out has its followers cancelled; a
        later run can take them.
      </p>
      {waiting.map((f) => {
        const c = chosen(f.family)
        const name = familyName(f.family)
        return (
          <div key={keyOf(f.family)} className="orch-pilot-family" role="group" aria-label={`Family ${name}`}>
            <div className="orch-pilot-family-head">
              <b>{name}</b>
              <span className="hint-sm">
                {f.pilots.length} pilot{f.pilots.length === 1 ? '' : 's'} · {f.followers} follow
              </span>
              <span className="spacer" />
              <span className="seg" role="group" aria-label={`Decision for ${name}`}>
                <button
                  className={`seg-btn${c.release ? ' on' : ''}`}
                  aria-label={`Release ${name}`}
                  onClick={() => set(f.family, { release: true })}
                >
                  Release
                </button>
                <button
                  className={`seg-btn${c.release ? '' : ' on'}`}
                  aria-label={`Leave out ${name}`}
                  onClick={() => set(f.family, { release: false })}
                >
                  Leave out
                </button>
              </span>
            </div>
            <ul className="orch-pilot-list">
              {f.pilots.map((t) => {
                const product = t.product ?? t.database ?? 'a product'
                const state = t.binding_state
                  ? MODEL_STATE_LABEL[t.binding_state]
                  : TASK_STATE[t.state]?.label
                return (
                  <li key={t.task_id}>
                    {t.database && t.chat_id ? (
                      <button
                        className="link-btn"
                        aria-label={`Open the pilot ${product}`}
                        onClick={() => p.onOpen(t.database!, t.chat_id!)}
                      >
                        {product}
                      </button>
                    ) : (
                      product
                    )}{' '}
                    {state ? <span className="orch-chip">{state}</span> : null}
                    <span className="hint-sm">
                      {' '}
                      {usd(t.cost_usd)}
                      {t.self_score != null ? ` · the worker's own score ${t.self_score} of 100` : ''}
                    </span>
                    {t.summary || t.note ? (
                      <div className="orch-pilot-summary">{t.summary ?? t.note}</div>
                    ) : null}
                  </li>
                )
              })}
            </ul>
            {f.knowledge.length ? (
              <div className="orch-pilot-knowledge" aria-label={`Knowledge from the pilots of ${name}`}>
                <span className="hint-sm">Knowledge they wrote:</span>
                <ul>
                  {f.knowledge.map((k) => (
                    <li key={k.id}>
                      <b>{k.id}</b> {k.topic}: {k.statement}
                      {valueText(k) ? ` (${valueText(k)})` : ''}
                      <span className="hint-sm"> · {scopeText(k.scope)}</span>
                      {k.estimated ? <span className="orch-chip">Estimate</span> : null}
                    </li>
                  ))}
                </ul>
              </div>
            ) : (
              <p className="hint-sm">The pilots wrote no knowledge entry.</p>
            )}
            {c.release && f.family ? (
              <label className="orch-field">
                <span>Playbook</span>
                <textarea
                  className="orch-input wide"
                  aria-label={`Playbook for ${name}`}
                  placeholder="Optional: what every follower of this family should do alike"
                  value={c.playbook}
                  maxLength={2000}
                  onChange={(e) => set(f.family, { playbook: e.target.value })}
                />
              </label>
            ) : null}
          </div>
        )
      })}
      <ForecastLine forecast={view.forecast} />
      <div className="orch-knowledge-actions">
        <button
          className="btn sm primary"
          aria-label="Release the chosen families"
          disabled={p.busy || p.blocked}
          title={p.blocked ? 'Another batch run is working.' : undefined}
          onClick={() => p.onRelease(decisions)}
        >
          {released
            ? `Release ${released} famil${released === 1 ? 'y' : 'ies'} and go on`
            : 'Leave all out and finish'}
        </button>
      </div>
    </section>
  )
}
