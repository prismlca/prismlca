/**
 * A saved version to look at: its products with their results as they stood, and one of them with its data and its
 * model (VersionProduct.tsx). A strip says at all times that this is not today. Nothing here can be changed.
 */
import { useEffect, useState } from 'react'

import { localTime } from './api'
import Pager from './Pager'
import { resultText } from './reviewApi'
import VersionProduct from './VersionProduct'
import { versionsApi, type VersionTable } from './versionsApi'
import { indicatorName, referenceText, stateText } from './versionText'

const PAGE = 100

export default function VersionView({
  versionId,
  onBack,
  onCompare,
  onOpenModel
}: {
  versionId: string
  onBack: () => void
  onCompare: () => void
  onOpenModel: (database: string) => void
}): JSX.Element {
  const [t, setT] = useState<VersionTable | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [q, setQ] = useState('')
  /** null every family; '' products without one. */
  const [family, setFamily] = useState<string | null>(null)
  const [offset, setOffset] = useState(0)
  const [productId, setProductId] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    const timer = setTimeout(
      () =>
        void versionsApi
          .table(versionId, { q, family, offset, limit: PAGE })
          .then((r) => live && setT(r))
          .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e))),
      q ? 300 : 0
    )
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [versionId, q, family, offset])

  if (!t)
    return (
      <div className="orch-results">
        <p className="empty">{error ?? 'Loading…'}</p>
        {error ? (
          <button className="btn sm" onClick={onBack}>
            All versions
          </button>
        ) : null}
      </div>
    )
  return (
    <div className="orch-results" role="region" aria-label={`Version ${t.name}`}>
      <div className="orch-version-strip" role="note" aria-label="Saved version">
        <span>
          <b>{t.name}</b>, saved {localTime(t.created_at)}. Read-only: shows the portfolio as it was then.
        </span>
        <span className="spacer" />
        {productId ? (
          <button className="btn sm" onClick={() => setProductId(null)}>
            All products
          </button>
        ) : (
          <button className="btn sm" onClick={onCompare}>
            Compare
          </button>
        )}
        <button className="btn sm" onClick={onBack}>
          All versions
        </button>
      </div>
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}
      {productId ? (
        <VersionProduct versionId={versionId} productId={productId} onOpenModel={onOpenModel} />
      ) : (
        <section className="orch-board-section" aria-label="Products of the version">
          {t.withdrawn.length ? (
            <p className="hint-sm" aria-label="Columns made private since">
              Made private since, and so taken out of this version too: {t.withdrawn.join(', ')}.
            </p>
          ) : null}
          <div className="orch-filters">
            <input
              className="orch-input"
              type="search"
              aria-label="Search the version"
              placeholder="Search name, key or family"
              value={q}
              onChange={(e) => {
                setQ(e.target.value)
                setOffset(0)
              }}
            />
            <select
              className="orch-select"
              aria-label="Family in the version"
              value={family === null ? '*' : family}
              onChange={(e) => {
                setFamily(e.target.value === '*' ? null : e.target.value)
                setOffset(0)
              }}
            >
              <option value="*">Every family</option>
              {t.families.map((f) => (
                <option key={f} value={f}>
                  {f || 'Without a family'}
                </option>
              ))}
            </select>
          </div>
          <div className="orch-table-wrap">
            <table className="orch-table" aria-label="Products of the version">
              <thead>
                <tr>
                  <th>Product</th>
                  <th>Family</th>
                  <th>Model</th>
                  <th>Reference</th>
                  {t.method_keys.map((k) => (
                    <th key={k} className="orch-indicator" title={indicatorName(k, true)}>
                      {indicatorName(k)}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {t.rows.map((r) => {
                  const name = r.name ?? r.key
                  return (
                    <tr key={r.product_id} className={r.delivery === 'missing' ? 'missing' : undefined}>
                      <td className="orch-name" title={r.key}>
                        <button
                          className="link-btn"
                          aria-label={`Open ${name} as it was`}
                          onClick={() => setProductId(r.product_id)}
                        >
                          {name}
                        </button>
                      </td>
                      <td>{r.family ?? ''}</td>
                      <td>
                        {stateText(r.state)}
                        {r.calculated === 'earlier' && Object.keys(r.results).length ? (
                          <div className="hint-sm">changed after its last calculation</div>
                        ) : null}
                      </td>
                      <td className="orch-reference">{r.why_empty ?? referenceText(r.reference)}</td>
                      {t.method_keys.map((k) => (
                        <td key={k} className="orch-num">
                          {r.results[k]
                            ? `${resultText(r.results[k].score)} ${r.results[k].unit ?? ''}`
                            : '—'}
                        </td>
                      ))}
                    </tr>
                  )
                })}
              </tbody>
            </table>
          </div>
          <Pager offset={offset} limit={PAGE} total={t.total} what="products" onPage={setOffset} />
        </section>
      )}
    </div>
  )
}
