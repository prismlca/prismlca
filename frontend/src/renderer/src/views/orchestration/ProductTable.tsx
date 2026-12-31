/**
 * The products of the current filter, a page at a time. A row opens the product; the checkboxes collect
 * products for the actions above the table (move, family, confirm, build models) — on this page, or every
 * product the filter matches. Where the table has little room (the product open beside it, a narrow window),
 * brand, key and size fold into a line under the name, so the model's columns stay in view.
 */
import type { Classification, ProductRow } from './api'
import { quantityText } from './api'
import Pager from './Pager'
import PilotChip from './PilotChip'
import type { ProductScore } from './reviewApi'
import { MODEL_STATE_LABEL } from './runApi'
import { LightChip } from './ScoreReasons'
import { ConcernsMark } from './WorkerConcerns'

export const STATE_LABEL: Record<Classification, string> = {
  pending: 'No family yet',
  proposed: 'Proposed',
  confirmed: 'Confirmed',
  unclassifiable: 'Unclassifiable'
}

/** The size a row shows: the content the data declare, a volume before a mass as a shelf label gives it. */
const size = (r: ProductRow): ProductRow['volume'] | undefined =>
  r.volume ?? r.mass_net ?? r.area ?? r.length ?? r.count

/** Brand, key and size on one line, for the name's cell when their own columns are folded away. */
const detailText = (r: ProductRow): string =>
  [r.brand, r.key, quantityText(size(r))].filter(Boolean).join(' · ')

/** Why a product's family wants a look: what the product was when the family was set. */
export const sinceText = (since: NonNullable<ProductRow['family_since']>): string =>
  `The family was set when the product was “${since.name ?? 'no name'}”` +
  `${since.category.length ? ` in ${since.category.join(' › ')}` : ''}. Its name or category changed since. ` +
  'Set another family, or confirm this one.'

interface Props {
  rows: ProductRow[]
  /** Each product's review priority and the worker's own score, by product id. */
  scores: Record<string, ProductScore>
  total: number
  /** Where the page starts, and how many rows a page has. */
  offset: number
  limit: number
  selected: Set<string>
  openId: string | null
  loading: boolean
  onToggle: (id: string) => void
  onToggleAll: (on: boolean) => void
  onOpen: (id: string) => void
  onPage: (offset: number) => void
  /** Check every product of the filter, not only this page's. */
  onSelectMatching: () => void
}

export default function ProductTable(p: Props): JSX.Element {
  const allOn = p.rows.length > 0 && p.rows.every((r) => p.selected.has(r.id))
  return (
    <div className="orch-table-wrap orch-product-wrap">
      <table className="orch-table orch-product-table" aria-label="Products">
        <thead>
          <tr>
            <th className="orch-check">
              <input
                type="checkbox"
                aria-label="Select all products on this page"
                checked={allOn}
                onChange={(e) => p.onToggleAll(e.target.checked)}
              />
            </th>
            <th>Product</th>
            <th className="orch-col-detail">Brand</th>
            <th className="orch-col-detail">Key</th>
            <th className="orch-col-detail">Size</th>
            <th>Family</th>
            <th>State</th>
            <th>Model</th>
            <th title="Review priority 0–100, coloured by the portfolio's thresholds">Review</th>
            <th title="The worker's own score of its model, 0–100">Own score</th>
          </tr>
        </thead>
        <tbody>
          {p.rows.map((r) => (
            <tr
              key={r.id}
              className={`${p.openId === r.id ? 'on' : ''}${p.selected.has(r.id) ? ' picked' : ''}${r.delivery === 'missing' ? ' missing' : ''}`}
              onClick={() => p.onOpen(r.id)}
            >
              <td className="orch-check" onClick={(e) => e.stopPropagation()}>
                <input
                  type="checkbox"
                  aria-label={`Select ${r.name ?? r.key}`}
                  checked={p.selected.has(r.id)}
                  onChange={() => p.onToggle(r.id)}
                />
              </td>
              <td className="orch-name" title={r.name ?? ''}>
                {r.name ?? <i>no name</i>}
                <PilotChip pilot={r.pilot} />
                {r.delivery === 'missing' ? (
                  <span className="orch-chip warn" title="Not in the latest delivery of its list">
                    missing
                  </span>
                ) : null}
                <span className="orch-name-detail">{detailText(r)}</span>
              </td>
              <td className="orch-brand orch-col-detail">{r.brand ?? ''}</td>
              <td className="orch-key orch-col-detail">{r.key}</td>
              <td className="orch-num orch-col-detail">{quantityText(size(r))}</td>
              <td className="orch-family">
                {r.family ?? ''}
                {r.family_since ? (
                  <span className="orch-chip warn" title={sinceText(r.family_since)}>
                    check
                  </span>
                ) : null}
                {r.near_duplicate_of ? (
                  <span className="orch-chip" title="A variant of another product in this list">
                    variant
                  </span>
                ) : null}
              </td>
              <td>
                <span className={`orch-state ${r.classification}`}>{STATE_LABEL[r.classification]}</span>
              </td>
              <td title={[r.model?.database, r.model?.stale_reason].filter(Boolean).join(' · ')}>
                {r.model ? (
                  <span className={`orch-model ${r.model.state}`}>
                    {MODEL_STATE_LABEL[r.model.state] ?? r.model.state}
                  </span>
                ) : null}
              </td>
              <td>
                <LightChip light={p.scores[r.id]?.light ?? null} priority={p.scores[r.id]?.priority} />
              </td>
              <td className="orch-num">
                {p.scores[r.id]?.self_score ?? ''}
                <ConcernsMark concerns={p.scores[r.id]?.concerns} product={r.name ?? r.key} />
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      {p.rows.length === 0 && !p.loading ? <p className="empty">No products here.</p> : null}
      {allOn && p.total > p.rows.length && p.selected.size < p.total ? (
        <div className="orch-more">
          <span>{p.selected.size.toLocaleString('en')} selected</span>
          <button className="btn sm" disabled={p.loading} onClick={p.onSelectMatching}>
            Select all {p.total.toLocaleString('en')} matching
          </button>
        </div>
      ) : null}
      <Pager
        offset={p.offset}
        limit={p.limit}
        total={p.total}
        what="products"
        busy={p.loading}
        onPage={p.onPage}
      />
    </div>
  )
}
