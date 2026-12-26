/**
 * One family in the pilots' release table: a row with its figures — the pilots' review lights, their own
 * scores and cost, the followers and what they are expected to cost, the knowledge the pilots wrote — and
 * the choice to release it, to send pilots back for revision or to leave it out (none yet for a family that waits while
 * its run goes on; none at all while a pilot of it is being revised). Opened, the row shows each pilot (PilotRow), the
 * knowledge entries every follower will read, and the playbook for the followers.
 */
import ClampText from './ClampText'
import EntryObjection from './EntryObjection'
import { readableText, scopeText, valueText } from './knowledgeApi'
import type { Light, ProductScore } from './reviewApi'
import { inRevision, noRevision, type Choice, type Family } from './pilotDecisions'
import PilotRow from './PilotRow'
import { usd } from './runApi'
import { LightChip } from './ScoreReasons'
import { rangeText } from './referenceApi'
import { resultText } from './reviewApi'

/** The columns of the release table, for the opened row to span them. */
export const FAMILY_COLUMNS = 9

const RANK: Record<Light, number> = { green: 1, yellow: 2, red: 3 }

/** The worst light among the family's pilots, or null while none has one. */
export function worstLight(f: Family, scores: Record<string, ProductScore>): Light | null {
  let worst: Light | null = null
  for (const t of f.pilots) {
    const light = scores[t.product_id]?.light
    if (light && (!worst || RANK[light] > RANK[worst])) worst = light
  }
  return worst
}

interface Props {
  family: Family
  name: string
  choice: Choice
  open: boolean
  scores: Record<string, ProductScore>
  /** What one follower of the family is expected to cost; null when the pilots' costs do not carry over. */
  perFollowerUsd: number | null
  onToggle: () => void
  onChoose: (c: Partial<Choice>) => void
  onOpen: (database: string, chatId: string) => void
}

function ownScores(f: Family, scores: Record<string, ProductScore>): string {
  const own = f.pilots
    .map((t) => t.self_score ?? scores[t.product_id]?.self_score)
    .filter((n): n is number => n != null)
  if (!own.length) return '–'
  const low = Math.min(...own)
  const high = Math.max(...own)
  return low === high ? String(low) : `${low}–${high}`
}

export default function PilotFamily(p: Props): JSX.Element {
  const { family: f, name, choice: c, scores } = p
  const cost = f.pilots.reduce((n, t) => n + t.cost_usd, 0)
  const working = inRevision(f)
  const unrevisable = noRevision(f)
  const estimated = f.knowledge.filter((k) => k.estimated).length
  const expected =
    c.action === 'leave_out' ? (
      <span className="orch-muted">cancelled</span>
    ) : c.action !== 'revise' && !working && p.perFollowerUsd != null && f.followers ? (
      `≈ ${usd(f.followers * p.perFollowerUsd)}`
    ) : (
      '–'
    )

  return (
    <tbody aria-label={`Family ${name}`}>
      <tr
        className={`orch-fam-row${p.open ? ' open' : ''}${c.action === 'leave_out' ? ' out' : ''}`}
        onClick={(e) => {
          if (!(e.target as HTMLElement).closest('button, textarea, a')) p.onToggle()
        }}
      >
        <td>
          <button
            className="orch-fam-toggle"
            aria-expanded={p.open}
            aria-label={`Pilots of ${name}`}
            onClick={p.onToggle}
          >
            <span className="orch-caret" aria-hidden="true">
              ▸
            </span>
            <span className="orch-fam-name">{name}</span>
          </button>
          {f.reasons?.map((r) => (
            <div key={r.task_id} className="hint-sm">
              Waits: {r.product ?? 'a pilot'} – {r.why}
            </div>
          ))}
        </td>
        <td className="orch-num">{f.pilots.length}</td>
        <td>
          <span className="orch-lights">
            {f.pilots.map((t) => {
              const s = scores[t.product_id]
              return s?.light ? <LightChip key={t.task_id} light={s.light} priority={s.priority} /> : null
            })}
          </span>
        </td>
        <td className="orch-num">{ownScores(f, scores)}</td>
        <td className="orch-num">{usd(cost)}</td>
        <td className="orch-num">{f.followers}</td>
        <td className="orch-num">{expected}</td>
        <td>
          {f.knowledge.length ? (
            <>
              {f.knowledge.length}
              {estimated ? <span className="orch-muted"> ({estimated} estimated)</span> : null}
            </>
          ) : (
            <span className="orch-muted">none</span>
          )}
        </td>
        <td>
          {working ? (
            <span className="orch-muted">Being revised</span>
          ) : (
            <span className="seg" role="group" aria-label={`Decision for ${name}`}>
              <button
                className={`seg-btn${c.action === 'release' ? ' on' : ''}`}
                aria-label={`Release ${name}`}
                aria-pressed={c.action === 'release'}
                onClick={() => p.onChoose({ action: 'release' })}
              >
                Release
              </button>
              <button
                className={`seg-btn${c.action === 'revise' ? ' on' : ''}`}
                aria-label={`Revise ${name}`}
                aria-pressed={c.action === 'revise'}
                disabled={unrevisable !== null}
                title={unrevisable ?? 'Send a pilot back to its worker with what should change'}
                onClick={() => p.onChoose({ action: 'revise' })}
              >
                Revise
              </button>
              <button
                className={`seg-btn${c.action === 'leave_out' ? ' on' : ''}`}
                aria-label={`Leave out ${name}`}
                aria-pressed={c.action === 'leave_out'}
                onClick={() => p.onChoose({ action: 'leave_out' })}
              >
                Leave out
              </button>
            </span>
          )}
        </td>
      </tr>
      {p.open ? (
        <tr className="orch-fam-detail">
          <td colSpan={FAMILY_COLUMNS}>
            <div className="orch-fam-body">
              <div>
                <h5>Pilots</h5>
                {f.literature?.ranges.map((r) => (
                  <p key={r.basis} className="hint-sm">
                    Literature range: {rangeText(r, resultText)}
                  </p>
                ))}
                {f.anchor_hint ? <p className="orch-reference-line off">{f.anchor_hint.detail}</p> : null}
                {f.pilots.map((t) => (
                  <PilotRow
                    key={t.task_id}
                    pilot={t}
                    score={scores[t.product_id]}
                    choice={c}
                    onChoose={p.onChoose}
                    onOpen={p.onOpen}
                  />
                ))}
              </div>
              <div>
                <h5>Knowledge they wrote: every follower of the family reads it</h5>
                {f.knowledge.length ? (
                  <div className="orch-fam-knowledge">
                    <table className="orch-table" aria-label={`Knowledge from the pilots of ${name}`}>
                      <thead>
                        <tr>
                          <th>Entry</th>
                          <th>Topic</th>
                          <th>Statement</th>
                          <th>Value</th>
                          <th>Applies to</th>
                        </tr>
                      </thead>
                      <tbody>
                        {f.knowledge.map((k) => (
                          <tr key={k.id}>
                            <td>{k.id}</td>
                            <td>{k.topic}</td>
                            <td className="orch-fam-statement">
                              <ClampText
                                text={readableText(k.statement, k.datasets)}
                                lines={2}
                                what={`the statement of ${k.id}`}
                              />
                              {k.objection ? <EntryObjection id={k.id} objection={k.objection} /> : null}
                            </td>
                            <td>
                              {valueText(k)}
                              {k.estimated ? <span className="orch-chip">Estimate</span> : null}
                            </td>
                            <td>{scopeText(k.scope)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                ) : (
                  <p className="orch-muted">The pilots wrote no knowledge entry.</p>
                )}
              </div>
              {c.action === 'release' && f.family ? (
                <label className="orch-fam-playbook">
                  <span>Playbook for the followers (optional)</span>
                  <textarea
                    className="orch-input wide"
                    aria-label={`Playbook for ${name}`}
                    placeholder="What every follower of this family should do alike"
                    value={c.playbook}
                    maxLength={2000}
                    onChange={(e) => p.onChoose({ playbook: e.target.value })}
                  />
                </label>
              ) : null}
            </div>
          </td>
        </tr>
      ) : null}
    </tbody>
  )
}
