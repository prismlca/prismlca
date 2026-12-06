/**
 * A product's canary reference: a published result for this product (or one just like it) that its built
 * model is checked against — the indicator, the value per piece as sold, the tolerance and where the value
 * comes from. The canary is never shown to the worker; the review queue lists how far the model is off.
 */
import { useEffect, useState } from 'react'

import { reviewApi, type Canary } from './reviewApi'

interface Props {
  productId: string
  canary: Canary | null
  /** The indicators the profile ticks (or the lead), offered for the reference. */
  methods: string[][]
  onChanged: () => void
}

export default function CanaryFields({ productId, canary, methods, onChanged }: Props): JSX.Element {
  const [editing, setEditing] = useState(false)
  const [method, setMethod] = useState('')
  const [value, setValue] = useState('')
  const [unit, setUnit] = useState('')
  const [tolerance, setTolerance] = useState('50')
  const [source, setSource] = useState('')
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setMethod(JSON.stringify(canary?.method ?? methods[0] ?? []))
    setValue(canary ? String(canary.value) : '')
    setUnit(canary?.unit ?? '')
    setTolerance(canary ? String(Math.round(canary.tolerance * 100)) : '50')
    setSource(canary?.source ?? '')
  }, [canary, methods, editing])

  const fail = (e: unknown): void => setError(e instanceof Error ? e.message : String(e))

  const save = (): void => {
    const v = Number(value.replace(',', '.'))
    const tol = Number(tolerance) / 100
    if (!Number.isFinite(v) || v === 0) return setError('The reference value is a number other than zero.')
    if (!(tol > 0 && tol <= 5)) return setError('The tolerance is between 1 and 500 %.')
    if (!source.trim()) return setError('Say where the value comes from.')
    const m = JSON.parse(method || '[]') as string[]
    if (!m.length) return setError('Choose the indicator.')
    reviewApi
      .setCanary(productId, { method: m, value: v, unit: unit.trim(), tolerance: tol, source: source.trim() })
      .then(() => {
        setEditing(false)
        setError(null)
        onChanged()
      })
      .catch(fail)
  }

  if (!editing)
    return (
      <div className="orch-canary">
        {canary ? (
          <p className="hint-sm">
            Reference {canary.value} {canary.unit} ({canary.method.slice(-2).join(' › ')}), ±
            {Math.round(canary.tolerance * 100)} % · {canary.source}
          </p>
        ) : (
          <p className="hint-sm">Not a canary.</p>
        )}
        <button className="btn sm" onClick={() => setEditing(true)}>
          {canary ? 'Change the reference' : 'Make it a canary'}
        </button>
        {canary ? (
          <button
            className="btn sm"
            onClick={() => reviewApi.clearCanary(productId).then(onChanged).catch(fail)}
          >
            No canary
          </button>
        ) : null}
        {error ? <p className="wb-error">{error}</p> : null}
      </div>
    )

  return (
    <div className="orch-canary" role="group" aria-label="Canary reference">
      <label className="orch-field">
        <span>Indicator</span>
        <select
          className="orch-select"
          aria-label="Canary indicator"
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
        <span>Value per piece</span>
        <span className="orch-canary-value">
          <input
            className="orch-input num"
            aria-label="Canary value"
            value={value}
            onChange={(e) => setValue(e.target.value)}
          />
          <input
            className="orch-input"
            aria-label="Canary unit"
            placeholder="kg CO2-Eq"
            value={unit}
            maxLength={60}
            onChange={(e) => setUnit(e.target.value)}
          />
        </span>
      </label>
      <label className="orch-field">
        <span>Tolerance ± %</span>
        <input
          className="orch-input num"
          type="number"
          min={1}
          max={500}
          aria-label="Canary tolerance"
          value={tolerance}
          onChange={(e) => setTolerance(e.target.value)}
        />
      </label>
      <label className="orch-field">
        <span>Source</span>
        <input
          className="orch-input wide"
          aria-label="Canary source"
          placeholder="Study, year, table"
          value={source}
          maxLength={500}
          onChange={(e) => setSource(e.target.value)}
        />
      </label>
      <div className="orch-knowledge-actions">
        <button className="btn sm primary" aria-label="Set the canary reference" onClick={save}>
          Set reference
        </button>
        <button className="btn sm" onClick={() => setEditing(false)}>
          Cancel
        </button>
      </div>
      {error ? <p className="wb-error">{error}</p> : null}
    </div>
  )
}
