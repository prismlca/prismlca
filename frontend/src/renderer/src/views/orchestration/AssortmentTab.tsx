/**
 * The footprint of everything a portfolio sells: units sold times the result per piece, summed over the portfolio
 * and browsed through its tree — category, family, product — the largest contribution first. The head says how much
 * of the assortment the sum covers and which delivery the units come from; a product that is not in it says why.
 * Nothing is extrapolated. Without sales figures, or on request, one piece of each product stands in the place of the
 * units sold: what the range is made of, not what was sold. The export holds sales figures, and its button says so.
 */
import { useEffect, useState } from 'react'

import { deliverBase64 } from '../../lib/download'
import AssortmentCharts from './AssortmentCharts'
import { assortmentApi, type AssortmentView, type Shown, type Sum } from './assortmentApi'
import { footprintText, leftOutText, percentText, ratioText, ratioTitle } from './assortmentText'
import Pager from './Pager'
import { methodName, resultText } from './reviewApi'
import { MODEL_STATE_LABEL } from './runApi'

const PAGE = 100
const SALES_IN_FILE = 'The file holds sales figures: whoever gets it, or any chat you attach it to, sees them'

interface Props {
  portfolioId: string
  onGoToChat: (database: string, chatId: string) => void
}

function Share({ value }: { value: number | null }): JSX.Element {
  return (
    <td className="orch-num orch-share">
      {percentText(value)}
      <span className="orch-bar" aria-hidden="true">
        <i className="fin" style={{ width: `${Math.min(100, Math.max(0, (value ?? 0) * 100))}%` }} />
      </span>
    </td>
  )
}

const covered = (s: Sum): string => (s.pieces > 0 ? percentText(s.pieces_counted / s.pieces) : '—')

const stateText = (state: string): string => MODEL_STATE_LABEL[state.replace(/ /g, '_')] ?? state

export default function AssortmentTab({ portfolioId, onGoToChat }: Props): JSX.Element {
  const [v, setV] = useState<AssortmentView | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [at, setAt] = useState<Shown & { offset: number }>({
    node: null,
    method: null,
    each: false,
    offset: 0
  })

  useEffect(() => {
    let live = true
    assortmentApi
      .view(portfolioId, { ...at, limit: PAGE })
      .then((r) => {
        if (!live) return
        // A list without sales figures has only the other sum to show.
        if (!at.each && !r.deliveries.some((d) => d.units)) return setAt((a) => ({ ...a, each: true }))
        setV(r)
        setError(null)
      })
      .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e)))
    return () => {
      live = false
    }
  }, [portfolioId, at])

  const open = (node: string | null): void => setAt((a) => ({ ...a, node, offset: 0 }))
  const exportAs = (format: 'xlsx' | 'csv'): void => {
    setBusy(true)
    assortmentApi
      .export(portfolioId, format, at.method)
      .then((f) => deliverBase64(f.base64, f.filename, f.mime))
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
      .finally(() => setBusy(false))
  }

  if (!v)
    return (
      <div className="orch-results">
        <p className="empty">{error ?? 'Loading…'}</p>
      </div>
    )

  if (!v.methods.length)
    return (
      <div className="orch-results" role="region" aria-label="Assortment">
        <p className="orch-empty">
          No result yet. Once models are built, this page adds them up along the tree: one piece of each
          product, or the units sold where the list has them.
        </p>
      </div>
    )

  const lists = v.deliveries.filter((d) => d.units)
  const unread = v.deliveries.reduce((n, d) => n + d.unread, 0)
  const s = v.here
  const states = Object.entries(s.states).sort((a, b) => b[1] - a[1])
  return (
    <div className="orch-results" role="region" aria-label="Assortment">
      <div className="orch-review-bar">
        <select
          className="orch-select"
          aria-label="Indicator"
          value={v.method ?? ''}
          disabled={!v.methods.length}
          onChange={(e) => setAt((a) => ({ ...a, method: e.target.value, offset: 0 }))}
        >
          {v.methods.map((m, i) => (
            <option key={v.method_keys[i]} value={v.method_keys[i]} title={m.join(' › ')}>
              {methodName(m)}
            </option>
          ))}
        </select>
        <div className="seg" role="group" aria-label="What is added up">
          <button
            className={`seg-btn${at.each ? '' : ' on'}`}
            aria-pressed={!at.each}
            disabled={!lists.length}
            title={lists.length ? 'Units sold times the result per piece' : 'The list has no units sold'}
            onClick={() => setAt((a) => ({ ...a, each: false, offset: 0 }))}
          >
            Units sold
          </button>
          <button
            className={`seg-btn${at.each ? ' on' : ''}`}
            aria-pressed={at.each}
            title="One piece of every product: what the range is made of, whatever sells"
            onClick={() => setAt((a) => ({ ...a, each: true, offset: 0 }))}
          >
            One of each
          </button>
        </div>
        <span className="spacer" />
        {lists.length ? <span className="hint-sm">Holds sales figures:</span> : null}
        <button
          className="btn sm"
          title={SALES_IN_FILE}
          disabled={busy || !lists.length}
          onClick={() => exportAs('xlsx')}
        >
          Export XLSX
        </button>
        <button
          className="btn sm"
          title={SALES_IN_FILE}
          disabled={busy || !lists.length}
          onClick={() => exportAs('csv')}
        >
          Export CSV
        </button>
      </div>
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}

      {!lists.length ? (
        <p className="wb-note orch-note">
          No units sold yet, so this counts one piece of each product. For the footprint of what was sold,
          import the product list with a column set to “Units sold” (Products → Import); the figures stay on
          this computer and no AI model sees them.
        </p>
      ) : null}
      <nav className="orch-crumbs" aria-label="Place in the assortment">
        {[{ id: null as string | null, name: 'Whole portfolio' }, ...v.path].map((p, i, all) =>
          i === all.length - 1 ? (
            <b key={p.id ?? ''} aria-current="page">
              {p.name}
            </b>
          ) : (
            <span key={p.id ?? ''}>
              <button className="link-btn" onClick={() => open(p.id)}>
                {p.name}
              </button>{' '}
              ›{' '}
            </span>
          )
        )}
      </nav>
      <section className="orch-tiles" aria-label="Footprint">
        <div className="orch-tile">
          <div className="orch-tile-label">
            {at.each ? 'Footprint of one piece of each' : 'Footprint of the units sold'}
          </div>
          <div className="orch-tile-value">{footprintText(s.footprint, v.unit)}</div>
          <div className="orch-tile-sub">
            {at.node ? `${percentText(s.share)} of the whole portfolio` : 'only the products in the sum'}
          </div>
        </div>
        <div className="orch-tile">
          <div className="orch-tile-label">Products in the sum</div>
          <div className="orch-tile-value">
            {s.counted.toLocaleString('en')} <small>of {s.products.toLocaleString('en')}</small>
          </div>
          <div className="orch-tile-sub">
            {at.each ? 'one piece each' : `${covered(s)} of the known pieces sold`}
          </div>
        </div>
        {at.each ? null : (
          <>
            <div className="orch-tile">
              <div className="orch-tile-label">Per revenue</div>
              <div className="orch-tile-value" title={ratioTitle(s.per_money)}>
                {ratioText(s.per_money, v.unit)}
              </div>
              <div className="orch-tile-sub">products with units and revenue in one delivery</div>
            </div>
            <div className="orch-tile">
              <div className="orch-tile-label">Per kg or l sold</div>
              <div className="orch-tile-value" title={ratioTitle(s.per_quantity)}>
                {ratioText(s.per_quantity, v.unit)}
              </div>
              <div className="orch-tile-sub">products whose data give a net mass or a volume</div>
            </div>
          </>
        )}
      </section>
      <AssortmentCharts
        portfolioId={portfolioId}
        node={at.node}
        method={at.method}
        each={at.each}
        place={v.path[v.path.length - 1]?.name ?? 'whole portfolio'}
        onOpen={open}
        onGoToChat={onGoToChat}
      />
      <div className="orch-notes">
        <p className="hint-sm">
          {leftOutText(s.reasons)} Nothing is extrapolated.
          {states.length && s.footprint !== null && s.footprint > 0
            ? ` The footprint comes from models that are ${states
                .map(([state, f]) => `${stateText(state).toLowerCase()} (${percentText(f / s.footprint!)})`)
                .join(', ')}.`
            : ''}
          {v.delisted
            ? ` ${v.delisted.toLocaleString('en')} products no longer in their list are not counted.`
            : ''}
          {unread
            ? ` ${unread.toLocaleString('en')} rows of the last delivery could not be imported and are missing here.`
            : ''}
        </p>
        {at.each ? null : (
          <p className="hint-sm">
            Units sold from{' '}
            {lists
              .map(
                (d) => `${d.units!.file}, column “${d.units!.column}”, imported ${d.units!.at.slice(0, 10)}`
              )
              .join('; ')}
            .{lists.length > 1 ? ' Add lists up only if their figures are for the same period.' : ''}
          </p>
        )}
      </div>

      {v.nodes.length ? (
        <section className="orch-board-section" aria-label="Contributions">
          <p className="hint-sm">
            The largest contribution first: it shows where the total comes from, not which products are
            better.
          </p>
          <table className="orch-table" aria-label="Contributions">
            <thead>
              <tr>
                <th>Category or family</th>
                <th>Footprint</th>
                <th>Share of the whole</th>
                <th>Products in the sum</th>
                {at.each ? null : (
                  <>
                    <th>Known pieces covered</th>
                    <th>Per revenue</th>
                    <th>Per kg or l sold</th>
                  </>
                )}
              </tr>
            </thead>
            <tbody>
              {v.nodes.map((n) => (
                <tr key={n.id} onClick={() => open(n.id)}>
                  <td className="orch-name">
                    <button className="link-btn" aria-label={`Open ${n.name}`}>
                      {n.name}
                    </button>
                  </td>
                  <td className="orch-num">{footprintText(n.footprint, v.unit)}</td>
                  <Share value={n.share} />
                  <td className="orch-num" title={leftOutText(n.reasons)}>
                    {n.counted.toLocaleString('en')} of {n.products.toLocaleString('en')}
                  </td>
                  {at.each ? null : (
                    <>
                      <td className="orch-num">{covered(n)}</td>
                      <td className="orch-num" title={ratioTitle(n.per_money)}>
                        {ratioText(n.per_money, v.unit)}
                      </td>
                      <td className="orch-num" title={ratioTitle(n.per_quantity)}>
                        {ratioText(n.per_quantity, v.unit)}
                      </td>
                    </>
                  )}
                </tr>
              ))}
            </tbody>
          </table>
        </section>
      ) : null}

      {v.total ? (
        <section className="orch-board-section" aria-label="Products here">
          <table className="orch-table" aria-label="Products here">
            <thead>
              <tr>
                <th>Product</th>
                <th>Footprint</th>
                <th>Share of the whole</th>
                {at.each ? null : (
                  <>
                    <th>Units sold</th>
                    <th>Result per unit sold</th>
                    <th>Per revenue</th>
                  </>
                )}
                <th>{at.each ? 'Per kg or l' : 'Per kg or l sold'}</th>
                <th>Model</th>
              </tr>
            </thead>
            <tbody>
              {v.rows.map((r) => {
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
                    </td>
                    {r.footprint === null ? (
                      <td className="hint-sm" colSpan={2}>
                        {r.why}
                      </td>
                    ) : (
                      <>
                        <td className="orch-num">{footprintText(r.footprint, v.unit)}</td>
                        <Share value={r.share} />
                      </>
                    )}
                    {at.each ? null : (
                      <>
                        <td className="orch-num">
                          {r.units === null ? '—' : `${r.units.toLocaleString('en')} ${r.sales_unit}`.trim()}
                        </td>
                        <td className="orch-num">
                          {r.per_piece === null ? '—' : `${resultText(r.per_piece)} ${v.unit ?? ''}`}
                        </td>
                        <td className="orch-num">{ratioText(r.per_money, v.unit)}</td>
                      </>
                    )}
                    <td className="orch-num" title={r.quantity_doubt ?? undefined}>
                      {r.quantity_doubt ? 'size in doubt' : ratioText(r.per_quantity, v.unit)}
                    </td>
                    <td>{stateText(r.state)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
          <Pager
            offset={at.offset}
            limit={PAGE}
            total={v.total}
            what="products"
            onPage={(offset) => setAt((a) => ({ ...a, offset }))}
          />
        </section>
      ) : null}
    </div>
  )
}
