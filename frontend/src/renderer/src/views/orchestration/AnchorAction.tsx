/**
 * Making a model its family's anchor: a preview first — how far the model is from its family's median and how many
 * of the family's models would then be off it — then the step itself, which accepts a model still waiting for review
 * with the usual check. The anchor's tolerance is the portfolio's unless one is set here. An anchor never changes a
 * model: models off it get points in their review priority, accepted ones a hint, and stay accepted.
 */
import { useState } from 'react'

import { referenceApi, type AnchorPreview } from './referenceApi'
import { resultText } from './reviewApi'

interface Props {
  bindingId: string
  /** Whether the model waits for review (it is accepted in the same step) or is accepted. */
  waiting: boolean
  isAnchor: boolean
  onChanged: () => void
}

function previewText(p: AnchorPreview): string {
  const unit = p.unit ? ` ${p.unit}` : ''
  if (!p.possible) return p.detail ?? 'This model cannot anchor its family.'
  const where =
    p.factor_to_median == null
      ? 'The family has no median to compare it with'
      : p.factor_to_median < 1.05
        ? `It lies at the family’s median (${resultText(p.median ?? 0)}${unit} per ${p.basis})`
        : `It lies a factor of ${p.factor_to_median.toFixed(1)} from the family’s median (${resultText(p.median ?? 0)}${unit} per ${p.basis})`
  return (
    `${resultText(p.value ?? 0)}${unit} per ${p.basis}. ${where}. With a tolerance of ×${p.tolerance}, ` +
    `${p.off} of the family’s ${p.members} models with a result per ${p.basis} would be off it.`
  )
}

export default function AnchorAction({ bindingId, waiting, isAnchor, onChanged }: Props): JSX.Element {
  const [preview, setPreview] = useState<AnchorPreview | null>(null)
  const [tolerance, setTolerance] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const fail = (e: unknown): void => setError(e instanceof Error ? e.message : String(e))
  const tol = (): number | undefined => {
    const t = Number(tolerance.replace(',', '.'))
    return tolerance.trim() && t > 1 ? t : undefined
  }

  const look = (): void => {
    setError(null)
    referenceApi.anchorPreview(bindingId, tol()).then(setPreview).catch(fail)
  }

  const make = (): void => {
    setBusy(true)
    referenceApi
      .setAnchor(bindingId, tol() ?? null, waiting)
      .then((r) => {
        if (!r.anchor) setError(r.accepted?.why ?? 'It was not accepted, so it is not the anchor.')
        else setPreview(null)
        onChanged()
      })
      .catch(fail)
      .finally(() => setBusy(false))
  }

  if (isAnchor)
    return (
      <div className="orch-supplier">
        <button
          className="btn sm"
          disabled={busy}
          onClick={() => referenceApi.clearAnchor(bindingId).then(onChanged).catch(fail)}
        >
          No longer the anchor
        </button>
        {error ? <p className="wb-error">{error}</p> : null}
      </div>
    )

  return (
    <div className="orch-supplier" role="group" aria-label="Anchor model">
      {preview ? (
        <>
          <p className="hint-sm">{previewText(preview)}</p>
          <label className="orch-field">
            <span>Tolerance ×</span>
            <input
              className="orch-input num"
              aria-label="Anchor tolerance"
              placeholder="portfolio default"
              value={tolerance}
              onChange={(e) => setTolerance(e.target.value)}
              onBlur={look}
            />
          </label>
          {preview.possible ? (
            <button className="btn sm primary" aria-label="Make it the anchor" disabled={busy} onClick={make}>
              {waiting ? 'Accept and make it the anchor' : 'Make it the anchor'}
            </button>
          ) : null}
          <button className="btn sm" onClick={() => setPreview(null)}>
            Cancel
          </button>
        </>
      ) : (
        <button className="btn sm" aria-label="Preview as anchor" onClick={look}>
          Make it its family’s anchor…
        </button>
      )}
      {error ? <p className="wb-error">{error}</p> : null}
    </div>
  )
}
