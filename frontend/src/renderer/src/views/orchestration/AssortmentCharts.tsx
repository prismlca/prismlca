/**
 * The pictures above the assortment's tables, for the open part of the tree: where its footprint comes from
 * (TreeChart.tsx), its largest products with how much they make up together, and how the footprint splits against the
 * revenue. They read the whole tree below the open node at once, so a click goes down to where the table goes.
 */
import { useEffect, useRef, useState } from 'react'

import { SaveIcon } from '../../components/icons'
import { deliverDataUrl } from '../../lib/download'
import { pngName } from '../results/chartUtils'
import { assortmentApi, type AgainstRevenue, type AssortmentChart } from './assortmentApi'
import { leaves, makeUp, type Leaf } from './assortmentTree'
import { footprintText, percentText } from './assortmentText'
import TreeChart, { type TreeKind } from './TreeChart'

/** Rows the list of the largest products and the comparison with revenue show. */
const LARGEST = 12

interface Props {
  portfolioId: string
  node: string | null
  method: string | null
  each: boolean
  /** The open place in the tree, for the name of a saved picture. */
  place: string
  onOpen: (node: string) => void
  onGoToChat: (database: string, chatId: string) => void
}

const wide = (part: number): { width: string } => ({ width: `${Math.min(100, Math.max(0, part * 100))}%` })

function Largest({
  all,
  unit,
  onGoToChat
}: {
  all: Leaf[]
  unit: string | null
  onGoToChat: Props['onGoToChat']
}): JSX.Element {
  const total = all.reduce((n, l) => n + l.footprint, 0)
  const most = makeUp(all, 0.8)
  const top = Math.max(0, all[0]?.footprint ?? 0)
  const shown = all.slice(0, LARGEST)
  let sum = 0
  return (
    <section className="orch-board-section orch-chart-card" aria-label="Largest products">
      <h4>Largest products</h4>
      <p className="hint-sm">
        {most !== null && all.length > 1
          ? `${most.toLocaleString('en')} of ${all.length.toLocaleString('en')} products make up 80 % of the footprint.`
          : 'The largest contribution first.'}
      </p>
      <table className="orch-bars" aria-label="Largest products">
        <thead>
          <tr>
            <th>Product</th>
            <th>Footprint</th>
            <th title="Its part of the footprint shown here">Share</th>
            <th title="This product and the larger ones together">Together</th>
          </tr>
        </thead>
        <tbody>
          {shown.map((l) => {
            sum += l.footprint
            return (
              <tr key={l.id}>
                <td>
                  {l.model && l.chat_id ? (
                    <button
                      className="link-btn"
                      title={l.name}
                      onClick={() => onGoToChat(l.model!, l.chat_id!)}
                    >
                      {l.name}
                    </button>
                  ) : (
                    <span title={l.name}>{l.name}</span>
                  )}
                  <span className="orch-bar" aria-hidden="true">
                    <i className="fin" style={wide(top > 0 ? l.footprint / top : 0)} />
                  </span>
                </td>
                <td>{footprintText(l.footprint, unit)}</td>
                <td>{percentText(total > 0 ? l.footprint / total : null)}</td>
                <td>{percentText(total > 0 ? sum / total : null)}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </section>
  )
}

function Revenue({ against }: { against: AgainstRevenue }): JSX.Element {
  const rows = against.rows.slice(0, LARGEST)
  const top = Math.max(...rows.flatMap((r) => [Math.abs(r.footprint), Math.abs(r.revenue)]))
  return (
    <section className="orch-board-section orch-chart-card" aria-label="Footprint against revenue">
      <h4>Footprint against revenue</h4>
      <p className="hint-sm orch-legend">
        <span>
          <i className="fin" />
          share of the footprint
        </span>
        <span>
          <i className="wrk" />
          share of the revenue
        </span>
        <span>
          {against.products.toLocaleString('en')} products with both, in {against.unit}
          {against.rows.length > LARGEST
            ? `; the ${LARGEST} largest of ${against.rows.length.toLocaleString('en')} rows`
            : ''}
        </span>
      </p>
      <table className="orch-bars pair" aria-label="Footprint against revenue">
        <thead className="orch-sr">
          <tr>
            <th>Category, family or product</th>
            <th>Shares</th>
            <th>Footprint, then revenue</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.id}>
              <td title={r.name}>{r.name}</td>
              <td>
                <span className="orch-bar" aria-hidden="true">
                  <i className="fin" style={wide(r.footprint / top)} />
                </span>
                <span className="orch-bar" aria-hidden="true">
                  <i className="wrk" style={wide(r.revenue / top)} />
                </span>
              </td>
              <td>
                {percentText(r.footprint)}
                <span>{percentText(r.revenue)}</span>
              </td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

export default function AssortmentCharts(p: Props): JSX.Element | null {
  const { portfolioId, node, method, each } = p
  const [chart, setChart] = useState<(AssortmentChart & { node: string | null }) | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [kind, setKind] = useState<TreeKind>('treemap')
  const registry = useRef(new Map<string, () => string>())
  /** The colours of the branches, per open node. */
  const colors = useRef(new Map<string, Map<string, string>>())

  useEffect(() => {
    let live = true
    assortmentApi
      .chart(portfolioId, { node, method, each })
      .then((c) => {
        if (!live) return
        setChart({ ...c, node })
        setError(null)
      })
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e)))
    return () => {
      live = false
    }
  }, [portfolioId, node, method, each])

  if (error) return <p className="wb-error">{error}</p>
  if (!chart?.children.length) return null
  const all = leaves(chart.children)
  // By the node the picture is of: until the next one is read, that is not the one just opened.
  const drawn = chart.node ?? ''
  const here = colors.current.get(drawn) ?? new Map<string, string>()
  colors.current.set(drawn, here)
  const credits = all.filter((l) => l.footprint < 0).length
  return (
    <div className={`orch-charts${chart.against_revenue ? ' three' : ''}`}>
      <section
        className="orch-board-section orch-chart-card orch-chart-main"
        aria-label="Where the footprint comes from"
      >
        <div className="orch-chart-head">
          <h4>Where the footprint comes from</h4>
          <span className="spacer" />
          <div className="seg" role="group" aria-label="Chart type">
            {(['treemap', 'sunburst'] as const).map((k) => (
              <button
                key={k}
                className={`seg-btn${kind === k ? ' on' : ''}`}
                aria-pressed={kind === k}
                onClick={() => setKind(k)}
              >
                {k === 'treemap' ? 'Treemap' : 'Sunburst'}
              </button>
            ))}
          </div>
          <button
            className="act-icon"
            aria-label="Save the footprint chart as PNG"
            title="Save this chart as PNG"
            onClick={() => {
              const png = registry.current.get('tree')
              if (png) deliverDataUrl(png(), pngName(`footprint ${p.place}`))
            }}
          >
            <SaveIcon />
          </button>
        </div>
        <p className="hint-sm">
          Click a category or family to open it.
          {credits
            ? ` ${credits.toLocaleString('en')} ${credits === 1 ? 'product' : 'products'} with a negative footprint cannot be drawn.`
            : ''}
        </p>
        <TreeChart
          items={chart.children}
          unit={chart.unit}
          kind={kind}
          colors={here}
          registry={registry}
          onOpen={p.onOpen}
        />
      </section>
      <Largest all={all} unit={chart.unit} onGoToChat={p.onGoToChat} />
      {chart.against_revenue ? <Revenue against={chart.against_revenue} /> : null}
    </div>
  )
}
