/**
 * A product's supplier value: what the customer says its result is — the indicator, the value per piece, kg, l, m² or m,
 * the tolerance as a factor, the boundary where it is known and where the value comes from. An import can bring it
 * (its own columns, never the briefing); a value set here replaces an imported one, and a later import leaves it.
 * It goes into the review priority only: neither the worker nor the reviewer ever sees it.
 */
import { useEffect, useState } from 'react'

import { reviewApi, type SupplierValue } from './reviewApi'

interface Props {
  productId: string
  supplier: SupplierValue | null
  /** The indicators the profile ticks (or the lead), offered for the value. */
  methods: string[][]
  onChanged: () => void
}

const PER = ['piece', 'kg', 'l', 'm²', 'm']
const BOUNDARIES = ['', 'cradle-to-gate', 'cradle-to-grave', 'gate-to-gate']

export default function SupplierValueFields({ productId, supplier, methods, onChanged }: Props): JSX.Element {
  const [editing, setEditing] = useState(false)
  const [method, setMethod] = useState('')
  const [value, setValue] = useState('')
  const [unit, setUnit] = useState('')
  const [per, setPer] = useState('piece')
  const [tolerance, setTolerance] = useState('1.5')
  const [boundary, setBoundary] = useState('')
  const [source, setSource] = useState('')
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setMethod(JSON.stringify(supplier?.method ?? methods[0] ?? []))
    setValue(supplier ? String(supplier.value) : '')
    setUnit(supplier?.unit ?? '')
    setPer(supplier?.per ?? 'piece')
    setTolerance(supplier ? String(supplier.tolerance) : '1.5')
    setBoundary(supplier?.boundary ?? '')
    setSource(supplier?.source ?? '')
  }, [supplier, methods, editing])

  const fail = (e: unknown): void => setError(e instanceof Error ? e.message : String(e))

  const save = (): void => {
    const v = Number(value.replace(',', '.'))
    const tol = Number(tolerance.replace(',', '.'))
    if (!Number.isFinite(v) || v === 0) return setError('The supplier value is a number other than zero.')
    if (!unit.trim()) return setError('Say the unit, as the result is written (kg CO2-Eq).')
    if (!(tol > 1 && tol <= 10)) return setError('The tolerance is a factor above 1 and at most 10.')
    if (!source.trim()) return setError('Say where the value comes from.')
    const m = JSON.parse(method || '[]') as string[]
    if (!m.length) return setError('Choose the indicator.')
    reviewApi
      .setSupplier(productId, {
        method: m,
        value: v,
        unit: unit.trim(),
        per,
        tolerance: tol,
        boundary,
        source: source.trim()
      })
      .then(() => {
        setEditing(false)
        setError(null)
        onChanged()
      })
      .catch(fail)
  }

  if (!editing)
    return (
      <div className="orch-supplier">
        {supplier ? (
          <p className="hint-sm">
            {supplier.value} {supplier.unit} per {supplier.per} ({supplier.method.slice(-2).join(' › ')}),
            within ×{supplier.tolerance}
            {supplier.boundary ? ` · ${supplier.boundary}` : ''} · {supplier.source || 'no source given'}
            {supplier.origin === 'import' ? ' · from the import' : ''}
          </p>
        ) : (
          <p className="hint-sm">No supplier value.</p>
        )}
        <button className="btn sm" onClick={() => setEditing(true)}>
          {supplier ? 'Change the supplier value' : 'Add a supplier value'}
        </button>
        {supplier ? (
          <button
            className="btn sm"
            onClick={() => reviewApi.clearSupplier(productId).then(onChanged).catch(fail)}
          >
            Remove
          </button>
        ) : null}
        {error ? <p className="wb-error">{error}</p> : null}
      </div>
    )

  return (
    <div className="orch-supplier" role="group" aria-label="Supplier value entry">
      <label className="orch-field">
        <span>Indicator</span>
        <select
          className="orch-select"
          aria-label="Supplier value indicator"
          value={method}
          onChange={(e) => setMethod(e.target.value)}
        >
          {methods.map((m) => (
            <option key={JSON.stringify(m)} value={JSON.stringify(m)}>
              {m.join(' › ')}
            </option>
          ))}
        </select>
      </label>
      <label className="orch-field">
        <span>Value</span>
        <span className="orch-supplier-value">
          <input
            className="orch-input num"
            aria-label="Supplier value"
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
          <input
            className="orch-input"
            aria-label="Supplier value unit"
            placeholder="kg CO2-Eq"
            value={unit}
            maxLength={60}
            onChange={(e) => setUnit(e.target.value)}
          />
          <select
            className="orch-select"
            aria-label="Supplier value basis"
            value={per}
            onChange={(e) => setPer(e.target.value)}
          >
            {PER.map((p) => (
              <option key={p} value={p}>
                per {p}
              </option>
            ))}
          </select>
        </span>
      </label>
      <label className="orch-field">
        <span>Tolerance ×</span>
        <input
          className="orch-input num"
          aria-label="Supplier value tolerance"
          value={tolerance}
          onChange={(e) => setTolerance(e.target.value)}
        />
      </label>
      <label className="orch-field">
        <span>Boundary</span>
        <select
          className="orch-select"
          aria-label="Supplier value boundary"
          value={boundary}
          onChange={(e) => setBoundary(e.target.value)}
        >
          {BOUNDARIES.map((b) => (
            <option key={b} value={b}>
              {b || 'not known'}
            </option>
          ))}
        </select>
      </label>
      <label className="orch-field">
        <span>Source</span>
        <input
          className="orch-input wide"
          aria-label="Supplier value source"
          placeholder="Supplier, document, year"
          value={source}
          maxLength={500}
          onChange={(e) => setSource(e.target.value)}
        />
      </label>
      <div className="orch-knowledge-actions">
        <button className="btn sm primary" aria-label="Set the supplier value" onClick={save}>
          Set value
        </button>
        <button className="btn sm" onClick={() => setEditing(false)}>
          Cancel
        </button>
      </div>
      {error ? <p className="wb-error">{error}</p> : null}
    </div>
  )
}
