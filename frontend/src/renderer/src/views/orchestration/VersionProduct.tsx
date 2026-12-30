/**
 * One product as a version holds it: its results and what they were calculated against, its data, the assumptions and
 * knowledge its model used, and the model as tables. A model of then is no model of the workspace; to see it on the
 * canvas it is opened as a copy (OpenCopy.tsx).
 */
import { useEffect, useState } from 'react'

import { localTime } from './api'
import { fieldLabel, fieldRows, fieldText } from './productFields'
import { resultText } from './reviewApi'
import OpenCopy from './OpenCopy'
import VersionModel from './VersionModel'
import { versionsApi, type VersionProduct as Stored } from './versionsApi'
import { indicatorName, referenceText, stateText } from './versionText'

const CALCULATED = {
  current: '',
  earlier: 'The model was changed after these results were calculated.',
  unknown: 'Whether these results are of the model below is not on record.'
} as const

function Rows({ rows }: { rows: (readonly [string, string])[] }): JSX.Element {
  return (
    <table className="orch-kv">
      <tbody>
        {rows.map(([label, value]) => (
          <tr key={label}>
            <th scope="row">{label}</th>
            <td>{value}</td>
          </tr>
        ))}
      </tbody>
    </table>
  )
}

function basisOf(p: Stored): (readonly [string, string])[] {
  const fu = p.basis?.functional_unit
  return [
    ['Reference', referenceText(p.reference)],
    ['Functional unit', [fu?.primary, fu?.secondary].filter(Boolean).join(', ') || '—'],
    ['System boundary', p.basis?.boundary || '—'],
    ['Life-cycle stages', p.basis?.stages?.join(', ') || '—'],
    ['Background', p.background?.database || '—'],
    ['Profile', p.basis ? `revision ${p.basis.profile_revision}` : 'not on record']
  ]
}

const fieldsOf = (fields: Record<string, unknown>): (readonly [string, string])[] =>
  fieldRows(fields).map(([k, v]) => [fieldLabel(k), fieldText(v)] as const)

export default function VersionProduct({
  versionId,
  productId,
  onOpenModel
}: {
  versionId: string
  productId: string
  /** Show a model that has just been made on the canvas. */
  onOpenModel: (database: string) => void
}): JSX.Element {
  const [p, setP] = useState<Stored | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [copying, setCopying] = useState(false)

  useEffect(() => {
    let live = true
    versionsApi
      .product(versionId, productId)
      .then((r) => live && setP(r))
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e)))
    return () => {
      live = false
    }
  }, [versionId, productId])

  if (!p) return <p className="empty">{error ?? 'Loading…'}</p>
  const results = p.method_keys.filter((k) => p.results[k])
  return (
    <>
      <section className="orch-board-section" aria-label="Product as it was">
        <h4>{p.name ?? p.key}</h4>
        <p className="hint-sm">
          {[
            p.key,
            p.family,
            p.place?.join(' › '),
            stateText(p.state),
            p.accepted_at ? `accepted ${localTime(p.accepted_at)}` : null
          ]
            .filter(Boolean)
            .join(' · ')}
        </p>
        {p.stale_reason ? <p className="hint-sm">{p.stale_reason}</p> : null}
        {p.withdrawn?.length ? (
          <p className="hint-sm">
            Made private since, and so taken out of this version too: {p.withdrawn.join(', ')}.
          </p>
        ) : null}
        <div className="orch-version-columns">
          <div>
            <h5>Results</h5>
            {results.length ? (
              <Rows
                rows={results.map(
                  (k) =>
                    [
                      indicatorName(k),
                      `${resultText(p.results[k].score)} ${p.results[k].unit ?? ''}`
                    ] as const
                )}
              />
            ) : (
              <p className="hint-sm">{p.why_empty}</p>
            )}
            {p.calculated && results.length && CALCULATED[p.calculated] ? (
              <p className="hint-sm">{CALCULATED[p.calculated]}</p>
            ) : null}
            {p.model ? (
              <>
                <h5>Calculated for</h5>
                <Rows rows={basisOf(p)} />
              </>
            ) : null}
          </div>
          <div>
            <h5>Product data</h5>
            <Rows rows={fieldsOf(p.fields)} />
            {p.built_fields ? (
              <details>
                <summary>The model was built on earlier product data</summary>
                <Rows rows={fieldsOf(p.built_fields)} />
              </details>
            ) : null}
          </div>
        </div>
      </section>
      {p.assumptions.length || p.knowledge.length ? (
        <section className="orch-board-section" aria-label="Assumptions and knowledge as they were">
          {p.assumptions.length ? (
            <>
              <h5>Assumptions</h5>
              <ul className="orch-version-list">
                {p.assumptions.map((a) => (
                  <li key={a.id}>
                    {a.statement}
                    {a.value !== undefined ? (
                      <b>
                        {' '}
                        {fieldText(a.value)} {a.unit ?? ''}
                      </b>
                    ) : null}
                    {a.basis ? <span className="hint-sm"> {a.basis}</span> : null}
                  </li>
                ))}
              </ul>
            </>
          ) : null}
          {p.knowledge.length ? (
            <>
              <h5>Knowledge entries used</h5>
              <ul className="orch-version-list">
                {p.knowledge.map((k) => (
                  <li key={k.id}>
                    <b>{k.topic ?? k.id}</b> {k.statement}{' '}
                    <span className="hint-sm">
                      {k.id}, version {k.version}
                    </span>
                  </li>
                ))}
              </ul>
            </>
          ) : null}
        </section>
      ) : null}
      {p.content ? (
        <VersionModel content={p.content} onOpenCopy={() => setCopying(true)} />
      ) : (
        <p className="empty">
          {p.model ? 'The content of the model could not be read when the version was saved.' : p.why_empty}
        </p>
      )}
      {copying && p.content ? (
        <OpenCopy
          versionId={versionId}
          versionName={p.version.name}
          productId={productId}
          model={p.content.model}
          onClose={() => setCopying(false)}
          onOpened={onOpenModel}
        />
      ) : null}
    </>
  )
}
