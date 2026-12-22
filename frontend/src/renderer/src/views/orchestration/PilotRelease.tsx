/**
 * The pilots' release: the families that wait for you — every one, in a run that built its pilots first and waits;
 * in a run that releases them itself, those with a pilot that did not end well, also while the run works. One row
 * per family (PilotFamily) gives the overview — the pilots' review lights, own scores and cost, the
 * followers and what they are expected to cost, the knowledge the pilots wrote — and opens to the pilots'
 * summaries, the knowledge entries every follower will read and the playbook. A family whose pilots have a
 * red light starts open. You release a family (its followers start, as copies of or beside the closest
 * pilot, as the profile says) or leave it out (its followers are cancelled); the bar at the bottom of the
 * card says what the followers are expected to cost and lets the run go on. Above the families, what the
 * pilots' reviewers doubted about the run's settings, once for the run (SettingDoubts).
 */
import { useState } from 'react'

import type { PilotSummary, ReleaseDecision, RunForecast } from '../../../../shared/orchestration'
import PilotFamily, { worstLight, type Choice } from './PilotFamily'
import { releasedForecast } from './pilotForecast'
import { usd } from './runApi'
import SettingDoubts from './SettingDoubts'
import { useScores } from './useScores'

interface Props {
  portfolioId: string
  view: { summary: PilotSummary; forecast: RunForecast }
  /** The run releases its families itself: nothing is decided until you say so, and the others go on. */
  automatic: boolean
  /** Your release is all the run waits for: it goes on with it. */
  goesOn: boolean
  busy: boolean
  /** Another run works: this one cannot go on now. */
  blocked: boolean
  onOpen: (database: string, chatId: string) => void
  onRelease: (decisions: ReleaseDecision[]) => void
}

const familyName = (f: string | null): string => f ?? 'Products without a family'
const keyOf = (f: string | null): string => f ?? ''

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

const families = (n: number): string => `${n} famil${n === 1 ? 'y' : 'ies'}`

/** What the button does with what is chosen. */
function releaseLabel(released: number, leftOut: number, undecided: number, goesOn: boolean): string {
  if (released) return `Release ${families(released)}${goesOn ? ' and go on' : ''}`
  if (!leftOut) return 'Choose what to release'
  return goesOn && !undecided ? 'Leave all out and finish' : `Leave out ${families(leftOut)}`
}

export default function PilotRelease(p: Props): JSX.Element | null {
  const { view } = p
  const [choice, setChoice] = useState<Record<string, Choice>>({})
  // Families you opened or closed; the others are open when their pilots have a red light.
  const [opened, setOpened] = useState<Record<string, boolean>>({})

  const waiting = view.summary.families.filter((f) =>
    p.automatic ? f.standing === 'held' && f.followers > 0 : !f.released && f.standing !== 'left_out'
  )
  const {
    scores,
    failed: noLights,
    reload: readLights
  } = useScores(
    p.portfolioId,
    0,
    waiting.flatMap((f) => f.pilots.map((t) => t.product_id))
  )

  if (!waiting.length) return null

  const chosen = (f: string | null): Choice =>
    choice[keyOf(f)] ?? { release: p.automatic ? null : true, playbook: '' }
  const set = (f: string | null, c: Partial<Choice>): void =>
    setChoice({ ...choice, [keyOf(f)]: { ...chosen(f), ...c } })
  const isOpen = (f: (typeof waiting)[number]): boolean =>
    opened[keyOf(f.family)] ?? worstLight(f, scores.scores) === 'red'
  const allOpen = waiting.every(isOpen)
  const perFollower = new Map(view.forecast.families.map((f) => [keyOf(f.family), f.perFollowerUsd]))
  const decisions: ReleaseDecision[] = waiting.flatMap((f) => {
    const { release, playbook } = chosen(f.family)
    return release === null ? [] : [{ family: f.family, release, playbook: playbook.trim() }]
  })
  const released = decisions.filter((d) => d.release).length
  const leftOut = decisions.length - released
  const undecided = waiting.length - decisions.length
  const pilots = waiting.reduce((n, f) => n + f.pilots.length, 0)
  const followers = waiting.reduce((n, f) => n + f.followers, 0)

  return (
    <section className="orch-card" role="region" aria-label="Pilot release">
      <div className="orch-card-head">
        <h4>Pilot release</h4>
        <span className="orch-card-count">
          {families(waiting.length)} · {pilots} pilot{pilots === 1 ? '' : 's'} · {followers} follower
          {followers === 1 ? '' : 's'} wait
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
        {p.automatic
          ? 'The run releases a family itself once all its pilots end well. These wait for you, each with the reason, and the others go on. '
          : ''}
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
        {decisions.length ? (
          <ForecastLine forecast={view.forecast} released={(f) => chosen(f).release === true} />
        ) : null}
        <span className="spacer" />
        <span className="orch-card-count">
          {released} released · {leftOut} left out{undecided ? ` · ${undecided} still waiting` : ''}
        </span>
        <button
          className="btn sm primary"
          disabled={p.busy || p.blocked || !decisions.length}
          title={p.blocked ? 'Another batch run is working.' : undefined}
          onClick={() => p.onRelease(decisions)}
        >
          {releaseLabel(released, leftOut, undecided, p.goesOn)}
        </button>
      </div>
    </section>
  )
}
