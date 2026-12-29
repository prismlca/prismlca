/**
 * Two states of a portfolio side by side: a version with another, or with today. Per product what changed in its data
 * and its model, and each indicator before and after. A difference stands only where both numbers mean the same thing;
 * elsewhere the cell says why there is none. The comparison is made once; its pages come from the same one, so today's
 * side is the same on all of them.
 */
import { useEffect, useState } from 'react'

import { localTime } from './api'
import Pager from './Pager'
import { changeText } from './productFields'
import { resultText } from './reviewApi'
import { TODAY, versionsApi, type ComparedResult, type Comparison, type VersionRow } from './versionsApi'
import { changesOf, differenceText, indicatorName } from './versionText'

const PAGE = 100

function Result({ r }: { r: ComparedResult | undefined }): JSX.Element {
  if (!r) return <td className="orch-num">—</td>
  const difference = differenceText(r)
  const after = `${resultText(r.after)} ${r.after_unit ?? r.unit ?? ''}`
  return (
    <td className="orch-num">
      {r.difference === 0
        ? after
        : `${resultText(r.before)}${r.after_unit ? ` ${r.unit ?? ''}` : ''} → ${after}`}
      <div className="hint-sm">{difference ?? r.why}</div>
    </td>
  )
}

export default function VersionCompare({
  versions,
  versionId,
  other,
  onChoose,
  onBack
}: {
  versions: VersionRow[]
  versionId: string
  other: string
  onChoose: (versionId: string, other: string) => void
  onBack: () => void
}): JSX.Element {
  const [made, setMade] = useState<string | null>(null)
  const [c, setC] = useState<Comparison | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [q, setQ] = useState('')
  const [everything, setEverything] = useState(false)
  const [offset, setOffset] = useState(0)
  /** Bumped to read today again. */
  const [again, setAgain] = useState(0)

  useEffect(() => {
    let live = true
    setMade(null)
    setC(null)
    setError(null)
    setOffset(0)
    versionsApi
      .compare(versionId, other)
      .then((r) => live && setMade(r.id))
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e)))
    return () => {
      live = false
    }
  }, [versionId, other, again])

  useEffect(() => {
    if (!made) return
    let live = true
    const timer = setTimeout(
      () =>
        void versionsApi
          .comparison(made, { q, everything, offset, limit: PAGE })
          .then((r) => live && setC(r))
          .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e))),
      q ? 300 : 0
    )
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [made, q, everything, offset])

  const today = c?.sides.find((s) => s.id === TODAY)
  const n = c?.counts
  return (
    <div className="orch-results" role="region" aria-label="Compare versions">
      <div className="orch-version-strip">
        <label>
          Compare{' '}
          <select
            className="orch-select"
            aria-label="Version to compare"
            value={versionId}
            onChange={(e) => onChoose(e.target.value, e.target.value === other ? TODAY : other)}
          >
            {versions.map((v) => (
              <option key={v.id} value={v.id}>
                {v.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          with{' '}
          <select
            className="orch-select"
            aria-label="Compare with"
            value={other}
            onChange={(e) => onChoose(versionId, e.target.value)}
          >
            <option value={TODAY}>Today</option>
            {versions
              .filter((v) => v.id !== versionId)
              .map((v) => (
                <option key={v.id} value={v.id}>
                  {v.name}
                </option>
              ))}
          </select>
        </label>
        {today ? (
          <span className="hint-sm">
            Today as of {localTime(today.at)}{' '}
            <button className="link-btn" onClick={() => setAgain((x) => x + 1)}>
              Read today again
            </button>
          </span>
        ) : null}
        <span className="spacer" />
        <button className="btn sm" onClick={onBack}>
          All versions
        </button>
      </div>
      {error ? <div className="wb-error">{error}</div> : null}
      {!c || !n ? (
        error ? null : (
          <p className="empty" role="status">
            Comparing…
          </p>
        )
      ) : (
        <section className="orch-board-section" aria-label="Differences">
          <h4>
            {c.sides[0].name} → {c.sides[1].name}
          </h4>
          <p className="hint-sm" aria-label="What changed">
            {n.products.toLocaleString('en')} products: {n.new.toLocaleString('en')} new,{' '}
            {n.gone.toLocaleString('en')} no longer in the product list, {n.data.toLocaleString('en')} with
            changed data, {n.models.toLocaleString('en')} with a new or changed model,{' '}
            {n.same.toLocaleString('en')} without any change.
          </p>
          <div className="orch-filters">
            <input
              className="orch-input"
              type="search"
              aria-label="Search the comparison"
              placeholder="Search name, key or family"
              value={q}
              onChange={(e) => {
                setQ(e.target.value)
                setOffset(0)
              }}
            />
            <label className="orch-check-label">
              <input
                type="checkbox"
                checked={everything}
                onChange={(e) => {
                  setEverything(e.target.checked)
                  setOffset(0)
                }}
              />{' '}
              Show products without a change too
            </label>
          </div>
          {c.rows.length ? (
            <div className="orch-table-wrap">
              <table className="orch-table orch-version-compare" aria-label="Differences per product">
                <thead>
                  <tr>
                    <th>Product</th>
                    <th>Family</th>
                    <th>What changed</th>
                    {c.method_keys.map((k) => (
                      <th key={k} className="orch-indicator" title={indicatorName(k, true)}>
                        {indicatorName(k)}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {c.rows.map((r) => (
                    <tr key={r.product_id}>
                      <td className="orch-version-wrap" title={r.key}>
                        {r.name ?? r.key}
                      </td>
                      <td>{r.family ?? ''}</td>
                      <td className="orch-version-wrap">
                        {changesOf(r).map((said) => (
                          <div key={said}>{said}</div>
                        ))}
                        {r.fields.map((f) => (
                          <div key={f.field} className="hint-sm">
                            {changeText(f)}
                          </div>
                        ))}
                      </td>
                      {c.method_keys.map((k) => (
                        <Result key={k} r={r.results[k]} />
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          ) : (
            <p className="empty">{q ? 'No product matches.' : 'Nothing differs between the two.'}</p>
          )}
          <Pager offset={offset} limit={PAGE} total={c.total} what="products" onPage={setOffset} />
        </section>
      )}
    </div>
  )
}
