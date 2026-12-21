/**
 * One research of a family's literature range, opened: each study with its verdict and, for a person to check the
 * arithmetic, what it published, the share of it inside the profile's boundary, and what the program made of it per
 * basis with the agent's working beside it; then what the search looked for. The program converts (main process
 * referenceStudies.ts), but the operands are the agent's: only a person can say whether they are right.
 */
import { resultText } from './reviewApi'
import type { LiteratureStudy, Research } from './referenceApi'

const usd = (n: number): string => `$${n.toFixed(2)}`

const span = (low: number | null, high: number | null): string =>
  low === null
    ? '—'
    : high === null || high === low
      ? resultText(low)
      : `${resultText(low)}–${resultText(high)}`

function StudyWorking({ s }: { s: LiteratureStudy }): JSX.Element {
  const share = s.boundary_share
  return (
    <div className="hint-sm">
      <div>
        Published: {span(s.value, s.value_high)} {s.unit}
        {s.functional_unit ? ` per ${s.functional_unit}` : ''}
        {s.boundary ? ` · ${s.boundary}` : ''}
        {s.indicator ? ` · ${s.indicator}` : ''}
      </div>
      {share !== null && share !== undefined && (share !== 1 || s.boundary_how) ? (
        <div>
          Inside the boundary: {resultText(share)}
          {s.boundary_how ? ` — ${s.boundary_how}` : ''}
        </div>
      ) : null}
      {(s.per_basis ?? []).map((b) => (
        <div key={b.basis}>
          Per {b.basis}: {span(b.low, b.high)}
          {b.how ? ` — ${b.how}` : ''}
        </div>
      ))}
      {s.source_class || s.confidence ? (
        <div>
          {[s.source_class, s.confidence ? `confidence ${s.confidence}` : ''].filter(Boolean).join(' · ')}
        </div>
      ) : null}
    </div>
  )
}

export default function ResearchDetail({ r }: { r: Research }): JSX.Element {
  return (
    <details className="orch-reference-detail">
      <summary>
        {r.studies.length} {r.studies.length === 1 ? 'study' : 'studies'} found,{' '}
        {r.studies.filter((s) => s.counted).length} counted · {usd(r.cost_usd)}
      </summary>
      {r.paragraph ? <p className="hint-sm">{r.paragraph}</p> : null}
      <ul className="orch-reference-studies">
        {r.studies.map((s, i) => (
          <li key={i} className={s.counted ? '' : 'hint-sm'}>
            {s.address ? (
              <button className="link-btn" onClick={() => void window.prism.openExternal(s.address)}>
                {s.citation}
              </button>
            ) : (
              s.citation
            )}{' '}
            — {s.verdict}
            <StudyWorking s={s} />
          </li>
        ))}
      </ul>
      {r.queries.length ? <p className="hint-sm">Searched for: {r.queries.join(' · ')}</p> : null}
    </details>
  )
}
