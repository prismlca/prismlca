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
  return (
    <section className="orch-board-section" aria-label="Batch health">
      <h4>Batch health</h4>
      {working && pause ? <div className="orch-run-note">{pause.note}</div> : null}
      {gates.length ? (
        <>
          <h5>Checks that failed</h5>
          <ul className="orch-health-list">
            {gates.map((g) => (
              <li key={`${g.gate}:${g.message}`}>
                <b>{g.times}×</b> {g.gate}: <span title={g.message}>{g.message}</span>
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {decisions.length ? (
        <>
          <h5>Open questions</h5>
          <ul className="orch-health-list">
            {decisions.map((d) => (
              <li key={d.question}>
                <b>{d.products === 1 ? '1 product' : `${d.products} products`}</b>: {d.question}
              </li>
            ))}
          </ul>
        </>
      ) : null}
      {legs.length ? (
        <>
          <h5>Where the money went</h5>
          <table className="orch-table orch-legs" aria-label="Cost per part of a turn">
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
        </>
      ) : null}
    </section>
  )
}
