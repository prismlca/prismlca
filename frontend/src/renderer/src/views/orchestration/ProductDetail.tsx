/**
 * One product: its family and why, the review of its model with its reference values, its fields with the column each
 * came from, and every delivery that changed it.
 */
import { useEffect, useState } from 'react'

import { PRODUCT_FIELDS } from '../../../../shared/orchestration'
import { localTime, orch, quantityText, type ProductDetail as Detail, type Quantity } from './api'
import { readWith } from './numberFormat'
import ProductReview from './ProductReview'
import { STATE_LABEL, sinceText } from './ProductTable'
import type { Scores } from './reviewApi'

const amount = (f: { value: number; unit: string | null }): string =>
  `${f.value.toLocaleString('en')}${f.unit ? ` ${f.unit}` : ''}`

const LABEL = new Map<string, string>(PRODUCT_FIELDS.map((f) => [f.id, f.label]))

function fieldLabel(key: string): string {
  if (key === 'category_hints') return 'Category'
  if (key.startsWith('extra.')) return key.slice(6)
  // A delivered cell the import could not read, apart from the field's value.
  if (key.startsWith('unread.')) return `${fieldLabel(key.slice(7))} (not read)`
  return LABEL.get(key) ?? key
}

function show(value: unknown): string {
  if (value === null || value === undefined || value === '') return '—'
  if (Array.isArray(value)) return value.join(' › ')
  if (typeof value === 'object' && 'value' in (value as object)) return quantityText(value as Quantity)
  return String(value)
}

interface Props {
  portfolioId: string
  productId: string
  /** Bumped by the page when products change, so an open product shows its new state. */
  rev: number
  /** The review of every product (priority, references), and a way to read it again after a change here. */
  scores: Scores
  onScoresChanged: () => void
  onClose: () => void
  onOpen: (id: string) => void
}

export default function ProductDetail(props: Props): JSX.Element {
  const { portfolioId, productId, rev, onClose, onOpen } = props
  const [p, setP] = useState<Detail | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    setError(null)
    orch
      .product(portfolioId, productId)
      .then((d) => live && setP(d))
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e)))
    return () => {
      live = false
    }
  }, [portfolioId, productId, rev])

  if (error)
    return (
      <aside className="orch-detail">
        <p className="empty">{error}</p>
      </aside>
    )
  if (!p)
    return (
      <aside className="orch-detail">
        <p className="empty">Loading…</p>
      </aside>
    )

  // Unread cell texts are not data: each shows as a missing row below, with what the cell said.
  const fields = Object.entries(p.fields).flatMap(([k, v]) =>
    k === 'unread'
      ? []
      : k === 'extra' && v && typeof v === 'object'
        ? Object.entries(v as Record<string, unknown>).map(([label, x]) => [`extra.${label}`, x] as const)
        : [[k, v] as const]
  )
  const secret = p.confidential
  const hidden: [string, string][] = [
    ...(secret?.revenue ? [['Sales revenue', amount(secret.revenue)] as [string, string]] : []),
    ...(secret?.units ? [['Units sold', amount(secret.units)] as [string, string]] : []),
    ...Object.entries(secret?.columns ?? {}).map(([k, v]) => [k, v ?? '—'] as [string, string])
  ]
  const missing = Object.entries(p.provenance).filter(([, prov]) => prov.missing)

  return (
    <aside className="orch-detail" aria-label="Product">
      <div className="orch-detail-head">
        <div className="rp-title">{p.name ?? p.key}</div>
        <button className="sheet-x" aria-label="Close product" onClick={onClose}>
          ✕
        </button>
      </div>
      <div className="orch-detail-sub">
        {p.key} · from {p.source}
        {p.delivery === 'missing' ? ' · not in the latest delivery' : ''}
      </div>

      <div className="subj-subhead">Family</div>
      <p className="orch-detail-family">
        <span className={`orch-state ${p.classification}`}>{STATE_LABEL[p.classification]}</span>{' '}
        {p.family ?? ''}
      </p>
      {p.family_since ? <p className="hint-sm">{sinceText(p.family_since)}</p> : null}
      {p.classification_note ? <p className="hint-sm">{p.classification_note}</p> : null}
      {p.duplicate ? (
        <p className="hint-sm">
          A variant of{' '}
          <button className="link-btn" onClick={() => onOpen(p.duplicate!.id)}>
            {p.duplicate.name ?? p.duplicate.key}
          </button>
        </p>
      ) : null}

      <ProductReview
        portfolioId={portfolioId}
        productId={productId}
        score={props.scores.scores[productId] ?? null}
        methods={props.scores.methods}
        onChanged={props.onScoresChanged}
      />

      <div className="subj-subhead">Data</div>
      <table className="orch-kv">
        <tbody>
          {fields.map(([k, v]) => {
            const prov = p.provenance[k]
            const from = prov?.column ?? prov?.columns?.join(', ')
            return (
              <tr key={k}>
                <th>{fieldLabel(k)}</th>
                <td>
                  {show(v)}
                  {prov?.converted ? <span className="orch-from">{prov.converted}</span> : null}
                  {from ? (
                    <span className="orch-from">
                      column {from}
                      {prov?.unit_column ? `, unit from ${prov.unit_column}` : ''}
                    </span>
                  ) : null}
                  {prov?.number_format ? (
                    <span className="orch-from">{readWith(prov.number_format)}</span>
                  ) : null}
                </td>
              </tr>
            )
          })}
          {missing.map(([k, prov]) => (
            <tr key={`missing-${k}`} className="missing">
              <th>{fieldLabel(k)}</th>
              <td>
                {prov.problem ?? 'empty'}
                {prov.from ? <span className="orch-from">read “{prov.from}”</span> : null}
              </td>
            </tr>
          ))}
        </tbody>
      </table>

      {hidden.length ? (
        <>
          <div className="subj-subhead">Private (no AI sees it)</div>
          <table className="orch-kv" aria-label="Private data">
            <tbody>
              {hidden.map(([k, v]) => (
                <tr key={k}>
                  <th>{k}</th>
                  <td>{v}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      ) : null}

      <div className="subj-subhead">Deliveries</div>
      <ul className="orch-history">
        {p.history.map((h) => (
          <li key={h.id}>
            <div>
              <b>Revision {h.rev}</b> · {localTime(h.taken_at, false)}
              {h.file ? ` · ${h.file}` : ''}
            </div>
            {h.rev === 1 ? (
              <div className="hint-sm">First delivery.</div>
            ) : (
              h.changes.map((c) => (
                <div key={c.field} className="hint-sm">
                  {fieldLabel(c.field)}: {show(c.before)} → {show(c.after)}
                </div>
              ))
            )}
          </li>
        ))}
      </ul>
    </aside>
  )
}
