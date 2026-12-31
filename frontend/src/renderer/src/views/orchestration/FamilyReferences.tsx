/**
 * The reference values of a portfolio's families, below their spread: each family's literature range (with whether it
 * still fits the profile, the studies it counted with their addresses, and what the search asked), its anchors (and
 * why one rests), and the hint when the family as a whole lies off its anchors. "Research again" for one family and
 * "Research missing" for all without a fitting range show first exactly what the search will be told and what it is
 * expected to cost; only the confirmation sends anything.
 */
import { useCallback, useEffect, useState } from 'react'

import type { ResearchPreview } from '../../../../shared/orchestration'
import ResearchDetail from './ResearchDetail'
import { rangeText, referenceApi, type References } from './referenceApi'
import { resultText } from './reviewApi'

interface Props {
  portfolioId: string
  /** The page's results changed (a research ended, an anchor was set): read again. */
  rev: number
  onChanged: () => void
}

const usd = (n: number): string => `$${n.toFixed(2)}`

function askedText(a: ResearchPreview['families'][number]['asked']): string {
  const parts = [
    a.product_kind,
    a.sizes.length ? `sizes ${a.sizes.join(', ')}` : '',
    a.indicator ? `${a.indicator}${a.unit ? ` (${a.unit})` : ''}` : '',
    a.boundary,
    a.stages.length ? `stages ${a.stages.join(', ')}` : '',
    a.country ? `market ${a.country}` : ''
  ]
  return parts.filter(Boolean).join(' · ')
}

export default function FamilyReferences({ portfolioId, rev, onChanged }: Props): JSX.Element | null {
  const [refs, setRefs] = useState<References | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [preview, setPreview] = useState<{
    families: string[] | null
    redo: boolean
    p: ResearchPreview
  } | null>(null)
  const [busy, setBusy] = useState(false)
  const [tolerance, setTolerance] = useState('')

  const fail = (e: unknown): void => setError(e instanceof Error ? e.message : String(e))
  const load = useCallback(
    () =>
      void referenceApi
        .overview(portfolioId)
        .then((r) => {
          setRefs(r)
          setTolerance(String(r.anchor_tolerance))
        })
        .catch(fail),
    [portfolioId]
  )
  useEffect(load, [load, rev])
  useEffect(
    () => window.prism.orchestration.onReferencesChanged((id) => id === portfolioId && (load(), onChanged())),
    [portfolioId, load, onChanged]
  )

  const ask = (families: string[] | null, redo: boolean): void => {
    setError(null)
    void window.prism.orchestration.previewResearch(portfolioId, families, redo).then((p) => {
      if ('error' in p) setError(p.error)
      else setPreview({ families, redo, p })
    })
  }
  const go = (): void => {
    if (!preview) return
    setBusy(true)
    void window.prism.orchestration
      .research(portfolioId, preview.families, preview.redo)
      .then((r) => {
        if ('error' in r) setError(r.error)
        setPreview(null)
        load()
        onChanged()
      })
      .finally(() => setBusy(false))
  }
  const saveTolerance = (): void => {
    const t = Number(tolerance.replace(',', '.'))
    if (!refs || t === refs.anchor_tolerance) return
    if (!(t > 1 && t <= 10)) return setError('The anchor tolerance is a factor above 1 and at most 10.')
    referenceApi
      .setAnchorTolerance(portfolioId, t)
      .then(() => (load(), onChanged()))
      .catch(fail)
  }

  if (!refs) return error ? <p className="wb-error">{error}</p> : null
  const names = [
    ...new Set([
      ...Object.keys(refs.families),
      ...refs.anchors.map((a) => a.family),
      ...Object.keys(refs.hints)
    ])
  ].sort()
  const toResearch = preview?.p.families.filter((f) => !f.why) ?? []

  return (
    <section className="orch-board-section" aria-label="Reference values">
      <h4>Reference values</h4>
      <div className="orch-review-bar">
        <span className="hint-sm">
          A literature range, a supplier value or an anchor model raises the review priority of a model far
          off it.
        </span>
        <span className="spacer" />
        <label className="orch-inline-field">
          <span>Anchor tolerance ×</span>
          <input
            className="orch-input num"
            aria-label="Portfolio anchor tolerance"
            value={tolerance}
            onChange={(e) => setTolerance(e.target.value)}
            onBlur={saveTolerance}
          />
        </label>
        <button
          className="btn sm"
          aria-label="Research missing literature ranges"
          onClick={() => ask(null, false)}
        >
          Research missing…
        </button>
      </div>
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}
      {preview ? (
        <div className="orch-ask" role="group" aria-label="Research preview">
          {preview.p.off ? <p>{preview.p.off}</p> : null}
          <p>
            {toResearch.length
              ? `${toResearch.length} ${toResearch.length === 1 ? 'family' : 'families'}, expected ${usd(preview.p.estimateUsd.low)}–${usd(preview.p.estimateUsd.high)} (each starts no further request once it has spent ${usd(preview.p.capUsd)}; the one under way can go past it). The search is told exactly this, never a brand or a product name:`
              : 'No family to research.'}
          </p>
          <ul>
            {preview.p.families.map((f) => (
              <li key={f.family} className={f.why ? 'hint-sm' : ''}>
                <b>{f.family}</b>: {f.why ? `left out — ${f.why}` : askedText(f.asked)}
              </li>
            ))}
          </ul>
          <div className="orch-ask-actions">
            <button
              className="btn sm primary"
              aria-label="Start the research"
              disabled={busy || !toResearch.length || !!preview.p.off}
              onClick={go}
            >
              {busy ? 'Researching…' : 'Research'}
            </button>
            <button className="btn sm" disabled={busy} onClick={() => setPreview(null)}>
              Cancel
            </button>
          </div>
        </div>
      ) : null}
      {names.length ? (
        <table className="orch-table compact orch-references" aria-label="Reference values per family">
          <thead>
            <tr>
              <th>Family</th>
              <th>Literature range</th>
              <th>Anchors</th>
              <th />
            </tr>
          </thead>
          <tbody>
            {names.map((name) => {
              const f = refs.families[name]
              const cur = f?.current
              const anchors = refs.anchors.filter((a) => a.family === name)
              const hint = refs.hints[name]
              return (
                <tr key={name}>
                  <td>{name}</td>
                  <td>
                    {cur?.outcome === 'found' ? (
                      cur.ranges.map((r) => <div key={r.basis}>{rangeText(r, resultText)}</div>)
                    ) : cur?.outcome === 'none' ? (
                      <span className="hint-sm">
                        Nothing comparable published{cur.note ? `: ${cur.note}` : ''}
                      </span>
                    ) : (
                      <span className="hint-sm">—</span>
                    )}
                    {cur && !f.fits ? (
                      <div className="hint-sm">
                        Researched for another indicator, boundary or market: not used.
                      </div>
                    ) : null}
                    {f?.latest?.outcome === 'running' ? (
                      <div className="hint-sm">Being researched…</div>
                    ) : null}
                    {f?.latest?.outcome === 'failed' ? (
                      <div className="hint-sm">The last research failed: {f.latest.note}</div>
                    ) : null}
                    {cur ? <ResearchDetail r={cur} /> : null}
                  </td>
                  <td>
                    {anchors.map((a) => (
                      <div key={a.binding_id} className={a.active ? '' : 'hint-sm'}>
                        {a.name ?? a.model}
                        {a.tolerance ? ` (×${a.tolerance})` : ''}
                        {a.rests ? ` — rests: ${a.rests}` : ''}
                      </div>
                    ))}
                    {hint ? <div className="orch-reference-line off">{hint.detail}</div> : null}
                  </td>
                  <td>
                    <button
                      className="btn sm"
                      aria-label={f?.latest ? `Research ${name} again` : `Research ${name}`}
                      disabled={f?.latest?.outcome === 'running'}
                      onClick={() => ask([name], true)}
                    >
                      {f?.latest ? 'Research again…' : 'Research…'}
                    </button>
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      ) : (
        <p className="hint-sm">No family has a literature range or an anchor yet.</p>
      )}
    </section>
  )
}
