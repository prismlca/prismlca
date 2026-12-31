/**
 * The top of the Results tab: how far the portfolio is — products with a result, where the models stand, the review
 * priorities — and the spread per family as a chart (SpreadChart.tsx), for any indicator and per piece or per kg, l
 * or counted unit.
 */
import { useEffect, useMemo, useRef, useState } from 'react'

import { SaveIcon } from '../../components/icons'
import { deliverDataUrl } from '../../lib/download'
import { pngName } from '../results/chartUtils'
import { LIGHT_LABEL, methodName, reviewApi, type Light, type ResultsChartData } from './reviewApi'
import { MODEL_STATE_LABEL } from './runApi'
import SpreadChart from './SpreadChart'
import { basesOf, PIECE, spreadRows } from './spreadPoints'

interface Part {
  key: string
  label: string
  n: number
  tone: string
}

/** Where a model stands, in the order it gets there, with the colour of its part of the bar. */
const STATES: [string, string][] = [
  ['accepted', 'fin'],
  ['needs review', 'wrk'],
  ['stale', 'held'],
  ['incomplete', 'wait'],
  ['needs attention', 'att']
]

const LIGHTS: [Light, string][] = [
  ['green', 'fin'],
  ['yellow', 'att'],
  ['red', 'bad']
]

function parts(d: ResultsChartData): Part[] {
  const label = (s: string): string => MODEL_STATE_LABEL[s.replace(/ /g, '_')] ?? s
  const known = STATES.map(([key, tone]) => ({ key, label: label(key), n: d.states[key] ?? 0, tone }))
  const others = Object.entries(d.states)
    .filter(([key]) => !STATES.some(([s]) => s === key))
    .map(([key, n]) => ({ key, label: label(key), n, tone: 'other' }))
  return [...known, ...others].filter((p) => p.n)
}

function Shares({ title, all }: { title: string; all: Part[] }): JSX.Element {
  const total = all.reduce((n, p) => n + p.n, 0)
  return (
    <div className="orch-tile">
      <div className="orch-tile-label">{title}</div>
      <div className="orch-bar" aria-hidden="true">
        {all.map((p) => (
          <i key={p.key} className={p.tone} style={{ width: `${(p.n / total) * 100}%` }} />
        ))}
      </div>
      <div className="orch-legend">
        {all.length
          ? all.map((p) => (
              <span key={p.key}>
                <i className={p.tone} />
                {p.n.toLocaleString('en')} {p.label.toLowerCase()}
              </span>
            ))
          : 'none yet'}
      </div>
    </div>
  )
}

interface Props {
  portfolioId: string
  rev: number
  onGoToChat: (database: string, chatId: string) => void
}

export default function ResultsOverview({ portfolioId, rev, onGoToChat }: Props): JSX.Element | null {
  const [d, setD] = useState<ResultsChartData | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [method, setMethod] = useState<string | null>(null)
  const [basis, setBasis] = useState(PIECE)
  const registry = useRef(new Map<string, () => string>())

  useEffect(() => {
    let live = true
    reviewApi
      .resultsChart(portfolioId, method)
      .then((c) => {
        if (!live) return
        setD(c)
        setError(null)
      })
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e)))
    return () => {
      live = false
    }
  }, [portfolioId, method, rev])

  const bases = useMemo(() => (d ? basesOf(d.points) : [PIECE]), [d])
  const on = bases.includes(basis) ? basis : PIECE
  const rows = useMemo(() => (d ? spreadRows(d, on) : []), [d, on])
  if (error) return <p className="wb-error">{error}</p>
  if (!d?.products) return null

  const shown = rows.reduce((n, r) => n + r.points.length, 0)
  const without = d.points.length - shown
  const per = on === PIECE ? 'piece' : on
  return (
    <>
      <div className="orch-tiles" role="group" aria-label="Overview">
        <div className="orch-tile">
          <div className="orch-tile-label">Products with a result</div>
          <div className="orch-tile-value">
            {(d.points.length + d.other_unit).toLocaleString('en')}{' '}
            <small>of {d.products.toLocaleString('en')}</small>
          </div>
          <div className="orch-tile-sub">
            {new Set(d.points.map((p) => p.family).filter(Boolean)).size.toLocaleString('en')} families
          </div>
        </div>
        <Shares title="Models" all={parts(d)} />
        <Shares
          title="Review priority"
          all={LIGHTS.map(([key, tone]) => ({
            key,
            label: LIGHT_LABEL[key],
            n: d.lights[key] ?? 0,
            tone
          })).filter((p) => p.n)}
        />
      </div>
      {d.method_keys.length ? (
        <section className="orch-board-section orch-chart-card" aria-label="Results by family">
          <div className="orch-chart-head">
            <h4>Results by family</h4>
            <span className="spacer" />
            <select
              className="orch-select"
              aria-label="Indicator of the chart"
              value={d.method ?? ''}
              onChange={(e) => setMethod(e.target.value)}
            >
              {d.methods.map((m, i) => (
                <option key={d.method_keys[i]} value={d.method_keys[i]} title={m.join(' › ')}>
                  {methodName(m)}
                </option>
              ))}
            </select>
            <select
              className="orch-select"
              aria-label="Results per"
              value={on}
              onChange={(e) => setBasis(e.target.value)}
            >
              {bases.map((b) => (
                <option key={b} value={b}>
                  {b === PIECE ? 'per piece as built' : `per ${b}`}
                </option>
              ))}
            </select>
            <button
              className="act-icon"
              aria-label="Save the chart of the results as PNG"
              disabled={!rows.length}
              title="Save this chart as PNG"
              onClick={() => {
                const png = registry.current.get('spread')
                if (png) deliverDataUrl(png(), pngName(`results by family per ${per}`))
              }}
            >
              <SaveIcon />
            </button>
          </div>
          {rows.length ? (
            <>
              <div className="orch-legend">
                <span>
                  <i className="wrk dot" />
                  one product, click to open its model
                </span>
                <span>
                  <i className="median" />
                  median of the family
                </span>
                {rows.some((r) => r.range) ? (
                  <span>
                    <i className="fin range" />
                    literature range
                  </span>
                ) : null}
                <span>
                  By name; families are not ranked against each other.
                  {without ? ` ${without.toLocaleString('en')} without a result per ${per}.` : ''}
                  {d.other_unit ? ` ${d.other_unit.toLocaleString('en')} in another unit left out.` : ''}
                </span>
              </div>
              <SpreadChart
                rows={rows}
                unit={`${d.unit} per ${per}`}
                registry={registry}
                onOpen={(p) => p.model && p.chat_id && onGoToChat(p.model, p.chat_id)}
              />
            </>
          ) : (
            <p className="hint-sm">No product has a result for this indicator.</p>
          )}
        </section>
      ) : null}
    </>
  )
}
