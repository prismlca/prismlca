/**
 * The pilots' release: a run that built its pilots first waits here until you have looked at them. One row
 * per family (PilotFamily) gives the overview — the pilots' review lights, own scores and cost, the
 * followers and what they are expected to cost, the knowledge the pilots wrote — and opens to the pilots'
 * summaries, the knowledge entries every follower will read and the playbook. A family whose pilots have a
 * red light starts open. You release a family (its followers start, as copies of or beside the closest
 * pilot, as the profile says) or leave it out (its followers are cancelled); the bar at the bottom of the
 * card says what the followers are expected to cost and lets the run go on. Above the families, what the
 * pilots' reviewers doubted about the run's settings, once for the run (SettingDoubts).
 */
import { useEffect, useState } from 'react'

import type { PilotSummary, ReleaseDecision, RunForecast } from '../../../../shared/orchestration'
import PilotFamily, { worstLight, type Choice } from './PilotFamily'
import { releasedForecast } from './pilotForecast'
import { usd } from './runApi'
import SettingDoubts from './SettingDoubts'
import { useScores } from './useScores'

interface Props {
  portfolioId: string
  runId: string
  /** The run record's last change: the pilots are read again when it moves. */
  updatedAt: string
  busy: boolean
  /** Another run works: this one cannot go on now. */
  blocked: boolean
  onOpen: (database: string, chatId: string) => void
  onRelease: (decisions: ReleaseDecision[]) => void
}

const familyName = (f: string | null): string => f ?? 'Products without a family'
const keyOf = (f: string | null): string => f ?? ''
const NO_CHOICE: Choice = { release: true, playbook: '' }

function ForecastLine({
  forecast,
  released
}: {
  forecast: RunForecast
  released: (family: string | null) => boolean
}): JSX.Element {
  const { expectedUsd, worstUsd, basis } = releasedForecast(forecast, released)
  return (
    <div className="orch-pilot-forecast" role="status" aria-label="Followers forecast">
      <b>Followers:</b> {expectedUsd !== null ? `about ${usd(expectedUsd)}, ` : ''}
      at most {usd(worstUsd)}
      {forecast.leftUsd !== null ? ` · ${usd(forecast.leftUsd)} of the budget left` : ''}
      <div className="hint-sm">{basis}</div>
    </div>
  )
}

export default function PilotRelease(p: Props): JSX.Element | null {
  const [view, setView] = useState<{ summary: PilotSummary; forecast: RunForecast } | null>(null)
  const [choice, setChoice] = useState<Record<string, Choice>>({})
  // Families you opened or closed; the others are open when their pilots have a red light.
  const [opened, setOpened] = useState<Record<string, boolean>>({})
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

  const waiting = view?.summary.families.filter((f) => !f.released) ?? []
  const {
    scores,
    failed: noLights,
    reload: readLights
  } = useScores(
    p.portfolioId,
    0,
    waiting.flatMap((f) => f.pilots.map((t) => t.product_id))
  )

  if (error) return <div className="wb-error">{error}</div>
  if (!view || !view.summary.waiting_for_release || !waiting.length) return null

  const chosen = (f: string | null): Choice => choice[keyOf(f)] ?? NO_CHOICE
  const set = (f: string | null, c: Partial<Choice>): void =>
    setChoice({ ...choice, [keyOf(f)]: { ...chosen(f), ...c } })
  const isOpen = (f: (typeof waiting)[number]): boolean =>
    opened[keyOf(f.family)] ?? worstLight(f, scores.scores) === 'red'
  const allOpen = waiting.every(isOpen)
  const perFollower = new Map(view.forecast.families.map((f) => [keyOf(f.family), f.perFollowerUsd]))
  const decisions: ReleaseDecision[] = waiting.map((f) => ({
    family: f.family,
    release: chosen(f.family).release,
    playbook: chosen(f.family).playbook.trim()
  }))
  const released = decisions.filter((d) => d.release).length
  const pilots = waiting.reduce((n, f) => n + f.pilots.length, 0)
  const followers = waiting.reduce((n, f) => n + f.followers, 0)

  return (
    <section className="orch-card" role="region" aria-label="Pilot release">
      <div className="orch-card-head">
        <h4>Pilot release</h4>
        <span className="orch-card-count">
          {waiting.length} famil{waiting.length === 1 ? 'y' : 'ies'} · {pilots} pilot{pilots === 1 ? '' : 's'}{' '}
          · {followers} follower{followers === 1 ? '' : 's'} wait
        </span>
        <span className="spacer" />
        <button
          className="link-btn orch-quiet-link"
          onClick={() => setOpened(Object.fromEntries(waiting.map((f) => [keyOf(f.family), !allOpen])))}
        >
          {allOpen ? 'Close all families' : 'Open all families'}
        </button>
      </div>
      <p className="orch-card-hint">
        Open a family to see its pilots and the knowledge they wrote: every follower of a released family
        reads it and starts from the closest pilot. A family you leave out has its followers cancelled; a
        later run can take them.
      </p>
      {noLights ? (
        <p className="orch-board-note orch-release-warn" role="alert">
          The review lights could not be read, so no family opens for a red light: open the families to look
          at their pilots.{' '}
          <button className="link-btn" onClick={readLights}>
            Try again
          </button>
        </p>
      ) : null}
      {view.summary.setting_doubts ? <SettingDoubts doubts={view.summary.setting_doubts} /> : null}
      <div className="orch-card-table">
        <table className="orch-table orch-fam-table" aria-label="Families and their pilots">
          <thead>
            <tr>
              <th>Family</th>
              <th className="orch-num">Pilots</th>
              <th title="Each pilot's review priority, coloured by the portfolio's thresholds">Review</th>
              <th className="orch-num" title="What the workers gave their own models, of 100">
                Own score
              </th>
              <th className="orch-num">Pilot cost</th>
              <th className="orch-num">Followers</th>
              <th className="orch-num" title="What the family's followers are expected to cost">
                Expected
              </th>
              <th>Knowledge</th>
              <th>Decision</th>
            </tr>
          </thead>
          {waiting.map((f) => {
            const key = keyOf(f.family)
            const open = isOpen(f)
            return (
              <PilotFamily
                key={key}
                family={f}
                name={familyName(f.family)}
                choice={chosen(f.family)}
                open={open}
                scores={scores.scores}
                perFollowerUsd={perFollower.get(key) ?? null}
                onToggle={() => setOpened({ ...opened, [key]: !open })}
                onChoose={(c) => set(f.family, c)}
                onOpen={p.onOpen}
              />
            )
          })}
        </table>
      </div>
      <div className="orch-release-bar">
        <ForecastLine forecast={view.forecast} released={(f) => chosen(f).release} />
        <span className="spacer" />
        <span className="orch-card-count">
          {released} released · {waiting.length - released} left out
        </span>
        <button
          className="btn sm primary"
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
