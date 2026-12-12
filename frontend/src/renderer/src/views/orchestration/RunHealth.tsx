/**
 * Batch health: what the run's records say across its products — the checks that keep failing with the
 * same message, the questions many products ask, and where the money went per part of a turn. A run
 * that works also says when one of its rules is about to pause it.
 */
import { LEG_LABEL, usd, type RunHealth as Health } from './runApi'

export default function RunHealth({
  health,
  working
}: {
  health: Health
  working: boolean
}): JSX.Element | null {
  const { gate_failures: gates, decisions, legs, pause } = health
  if (!gates.length && !decisions.length && !legs.length && !(working && pause)) return null
  const said = [
    gates.length ? `${gates.length} failing check${gates.length === 1 ? '' : 's'}` : '',
    decisions.length ? `${decisions.length} open question${decisions.length === 1 ? '' : 's'}` : ''
  ].filter(Boolean)
  return (
    <section className="orch-card" aria-label="Batch health">
      <div className="orch-card-head">
        <h4>Batch health</h4>
        {said.length ? <span className="orch-card-count">{said.join(' · ')}</span> : null}
      </div>
      {working && pause ? <p className="orch-board-note">{pause.note}</p> : null}
      <div className="orch-health">
        {gates.length ? (
          <div>
            <h5>Checks that failed</h5>
            <div className="orch-health-table">
              <table className="orch-table" aria-label="Checks that failed">
                <thead>
                  <tr>
                    <th className="orch-num">Times</th>
                    <th>Check</th>
                    <th>Message</th>
                  </tr>
                </thead>
                <tbody>
                  {gates.map((g) => (
                    <tr key={`${g.gate}:${g.message}`}>
                      <td className="orch-num">{g.times}×</td>
                      <td>{g.gate}</td>
                      <td className="orch-wrap">{g.message}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : null}
        {decisions.length ? (
          <div>
            <h5>Open questions</h5>
            <div className="orch-health-table">
              <table className="orch-table" aria-label="Open questions">
                <thead>
                  <tr>
                    <th className="orch-num">Products</th>
                    <th>Question</th>
                  </tr>
                </thead>
                <tbody>
                  {decisions.map((d) => (
                    <tr key={d.question}>
                      <td className="orch-num">{d.products}</td>
                      <td className="orch-wrap">{d.question}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : null}
        {legs.length ? (
          <div>
            <h5>Where the money went</h5>
            <div className="orch-health-table">
              <table className="orch-table" aria-label="Cost per part of a turn">
                <thead>
                  <tr>
                    <th>Part</th>
                    <th className="orch-num">Requests</th>
                    <th className="orch-num">Cost</th>
                    <th className="orch-num">Dearest request</th>
                  </tr>
                </thead>
                <tbody>
                  {legs.map((l) => (
                    <tr key={l.leg}>
                      <td>{LEG_LABEL[l.leg] ?? l.leg}</td>
                      <td className="orch-num">{l.requests}</td>
                      <td className="orch-num">{usd(l.cost_usd)}</td>
                      <td className="orch-num">{usd(l.dearest_usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        ) : null}
      </div>
    </section>
  )
}
