/**
 * A portfolio's results: how far it is and every product by family as a chart (ResultsOverview.tsx), the spread of the lead indicator within each family (per piece as built, and per
 * kg, l, m², m or counted unit of product), then every product with the result of each indicator and where it stands. An
 * accepted model shows what was accepted; one waiting for review what it was published with. A product
 * without a result says why. No ranking across families. The products come a page at a time, searchable and
 * by family, each with its supplier value where the customer delivered one. Below the spread, the families'
 * reference values (FamilyReferences.tsx). The export writes every product, one row per product and indicator or one
 * row per product, as XLSX or CSV.
 */
import { useCallback, useEffect, useState } from 'react'

import { deliverBase64 } from '../../lib/download'
import FamilyReferences from './FamilyReferences'
import Pager from './Pager'
import PilotChip from './PilotChip'
import { MODEL_STATE_LABEL } from './runApi'
import { methodName, resultText, reviewApi, type ResultsTable, type Spread } from './reviewApi'
import ResultsOverview from './ResultsOverview'
import { LightChip } from './ScoreReasons'

function spreadText(s: Spread | null, unit: string): string {
  if (!s) return '—'
  if (s.n === 1) return `${resultText(s.median)} ${unit}`
  return `${resultText(s.median)} ${unit} (${resultText(s.min)} – ${resultText(s.max)}, n = ${s.n})`
}

const PAGE = 100

interface Props {
  portfolioId: string
  onGoToChat: (database: string, chatId: string) => void
}

export default function ResultsTab({ portfolioId, onGoToChat }: Props): JSX.Element {
  const [t, setT] = useState<ResultsTable | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [q, setQ] = useState('')
  /** null every family; '' products without one. */
  const [family, setFamily] = useState<string | null>(null)
  const [offset, setOffset] = useState(0)
  const [layout, setLayout] = useState<'long' | 'wide'>('long')
  /** Bumped when a research ends or an anchor changes: the scores change with them. */
  const [rev, setRev] = useState(0)
  const changed = useCallback(() => setRev((n) => n + 1), [])

  useEffect(() => {
    setOffset(0)
  }, [portfolioId, q, family])

  useEffect(() => {
    let live = true
    // Each page is scored over the whole portfolio (half a second at a thousand products): a search waits
    // for a pause in typing.
    const timer = setTimeout(
      () =>
        void reviewApi
          .results(portfolioId, { offset, limit: PAGE, q, family })
          .then((r) => live && setT(r))
          .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e))),
      q ? 300 : 0
    )
    return () => {
      live = false
      clearTimeout(timer)
    }
  }, [portfolioId, offset, q, family, rev])

  const exportAs = (format: 'xlsx' | 'csv'): void => {
    setBusy(true)
    reviewApi
      .exportResults(portfolioId, format, layout)
      .then((f) => deliverBase64(f.base64, f.filename, f.mime))
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false))
  }

  if (!t)
    return (
      <div className="orch-results">
        {error ? <p className="empty">{error}</p> : <p className="empty">Loading…</p>}
      </div>
    )

  if (!t.products)
    return (
      <div className="orch-results" role="region" aria-label="Results">
        <p className="orch-empty">
          No products yet. Import a product list on the Products tab; what its models come to shows here.
        </p>
      </div>
    )

  const lead = methodName(t.lead)
  return (
    <div className="orch-results" role="region" aria-label="Results">
      <div className="orch-review-bar">
        <span className="hint-sm">
          {t.background ? `Background: ${t.background}` : ''}
          {lead ? `${t.background ? ' · ' : ''}lead indicator ${lead}` : ''}
        </span>
        <span className="spacer" />
        <select
          className="orch-select"
          aria-label="Export layout"
          value={layout}
          onChange={(e) => setLayout(e.target.value as 'long' | 'wide')}
        >
          <option value="long">One row per product and indicator</option>
          <option value="wide">One row per product</option>
        </select>
        <button className="btn sm" disabled={busy || !t.products} onClick={() => exportAs('xlsx')}>
          Export XLSX
        </button>
        <button className="btn sm" disabled={busy || !t.products} onClick={() => exportAs('csv')}>
          Export CSV
        </button>
      </div>
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}

      <ResultsOverview portfolioId={portfolioId} rev={rev} onGoToChat={onGoToChat} />

      <section className="orch-board-section" aria-label="Spread per family">
        <h4>Spread per family{lead ? ` · ${lead}` : ''}</h4>
        <p className="hint-sm">Median, with the lowest and highest where a family has several results.</p>
        <table className="orch-table compact" aria-label="Spread per family">
          <thead>
            <tr>
              <th>Family</th>
              <th>With a result</th>
              <th>Per piece as built</th>
              <th>Per kg</th>
              <th>Per l</th>
              <th>Per other unit</th>
            </tr>
          </thead>
          <tbody>
            {t.families.map((f) => (
              <tr key={f.family ?? ''}>
                <td>{f.family ?? <i>without a family</i>}</td>
                <td className="orch-num">
                  {f.with_result} of {f.products}
                  {f.doubtful ? (
                    <div
                      className="hint-sm"
                      title="Their delivered quantity is confirmed wrong; see the review queue"
                    >
                      {f.doubtful} not per kg, l or other unit
                    </div>
                  ) : null}
                </td>
                <td className="orch-num">{spreadText(f.per_piece, f.unit ?? '')}</td>
                <td className="orch-num">{spreadText(f.per_kg, f.unit ?? '')}</td>
                <td className="orch-num">{spreadText(f.per_l, f.unit ?? '')}</td>
                <td className="orch-num">
                  {f.per_count?.length
                    ? f.per_count.map((c) => `${spreadText(c, f.unit ?? '')} per ${c.unit}`).join('; ')
                    : '—'}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </section>

      <FamilyReferences portfolioId={portfolioId} rev={rev} onChanged={changed} />

      <section className="orch-board-section" aria-label="Results per product">
        <h4>Results per product</h4>
        <div className="orch-filters">
          <input
            className="orch-input"
            type="search"
            aria-label="Search results"
            placeholder="Search name, key or family"
            value={q}
            onChange={(e) => setQ(e.target.value)}
          />
          <select
            className="orch-select"
            aria-label="Family"
            value={family === null ? '*' : family}
            onChange={(e) => setFamily(e.target.value === '*' ? null : e.target.value)}
          >
            <option value="*">Every family</option>
            {t.families.map((f) => (
              <option key={f.family ?? ''} value={f.family ?? ''}>
                {f.family ?? 'Without a family'}
              </option>
            ))}
          </select>
        </div>
        <div className="orch-table-wrap">
          <table className="orch-table" aria-label="Results per product">
            <thead>
              <tr>
                <th>Product</th>
                <th>Family</th>
                <th>Model</th>
                <th>Light</th>
                <th>Reference</th>
                {t.methods.map((m, i) => (
                  <th key={t.method_keys[i]} className="orch-indicator" title={m.join(' › ')}>
                    {methodName(m)}
                  </th>
                ))}
                <th title="The value the customer delivered, and how the model stands against it">
                  Supplier value
                </th>
              </tr>
            </thead>
            <tbody>
              {t.rows.map((r) => {
                const name = r.name ?? r.key
                return (
                  <tr key={r.product_id}>
                    <td className="orch-name" title={r.key}>
                      {r.model && r.chat_id ? (
                        <button
                          className="link-btn"
                          aria-label={`Open the model ${name}`}
                          onClick={() => onGoToChat(r.model!, r.chat_id!)}
                        >
                          {name}
                        </button>
                      ) : (
                        name
                      )}
                      <PilotChip pilot={r.pilot} />
                    </td>
                    <td>{r.family ?? ''}</td>
                    <td>{MODEL_STATE_LABEL[r.state.replace(/ /g, '_')] ?? r.state}</td>
                    <td>
                      <LightChip light={r.light} priority={r.priority} />
                    </td>
                    <td className="hint-sm orch-reference">{r.reference ?? ''}</td>
                    {r.empty ? (
                      <td className="hint-sm" colSpan={Math.max(1, t.methods.length)}>
                        {r.empty}
                      </td>
                    ) : (
                      t.method_keys.map((k) => {
                        const v = r.values[k]
                        return (
                          <td
                            key={k}
                            className="orch-num"
                            title={
                              v
                                ? v.origin === 'accepted'
                                  ? 'Accepted'
                                  : 'Checked, not accepted yet'
                                : 'Not calculated'
                            }
                          >
                            {v ? `${resultText(v.score)} ${v.unit ?? ''}` : '—'}
                          </td>
                        )
                      })
                    )}
                    <td
                      className={`orch-num orch-reference-line ${r.reference_check?.supplier?.state ?? ''}`}
                      title={r.reference_check?.supplier?.detail ?? r.supplier?.source ?? ''}
                    >
                      {r.supplier
                        ? `${resultText(r.supplier.value)} ${r.supplier.unit} per ${r.supplier.per}`
                        : ''}
                    </td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
        {!t.rows.length ? (
          <p className="empty">{t.products ? 'No product matches.' : 'No products yet.'}</p>
        ) : null}
        <Pager offset={offset} limit={PAGE} total={t.total} what="products" onPage={setOffset} />
      </section>
    </div>
  )
}
