import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen } from '@testing-library/react'

import { renderWithPrism } from '../../test/render'
import type { Preview, ProductRow } from './api'
import ImportPreview from './ImportPreview'
import ProductTable from './ProductTable'
import type { ReviewItem as Item } from './reviewApi'
import ReviewItem from './ReviewItem'
import WorkOrdersTab from './WorkOrdersTab'

/**
 * A delivery with a new name or category keeps the product's family; the person is told before the import and
 * finds the product marked afterwards, with what it was when the family was set.
 */
const preview = (kept: number): Preview => ({
  stats: { rows: 1, new: 0, changed: 1, unchanged: 0, reappeared: 0, missing: 0, invalid: 0, warnings: 0 },
  kept_families: kept,
  key: ['article_no'],
  new: [],
  changed: [
    {
      product_id: 'x',
      row: 2,
      key: 'A-1',
      name: 'Conditioner Mild',
      reappeared: false,
      kept_family: kept ? 'Shampoo' : null,
      changes: [{ field: 'name', before: 'Shampoo Mild', after: 'Conditioner Mild' }]
    }
  ],
  reappeared: [],
  missing: [],
  invalid: [],
  warnings: []
})

const row = (since: ProductRow['family_since']): ProductRow => ({
  id: 'x',
  key: 'A-1',
  name: 'Conditioner Mild',
  brand: null,
  category: ['Conditioner'],
  mass_net: null,
  volume: null,
  family: 'Shampoo',
  family_since: since,
  classification: 'confirmed',
  classification_note: null,
  near_duplicate_of: null,
  delivery: 'present',
  node_id: null,
  node_origin: null,
  revisions: 2,
  revised_at: null,
  source: 'List',
  model: null
})

const table = (since: ProductRow['family_since']): void => {
  render(
    <ProductTable
      rows={[row(since)]}
      scores={{}}
      total={1}
      offset={0}
      limit={200}
      selected={new Set()}
      openId={null}
      loading={false}
      onToggle={() => {}}
      onToggleAll={() => {}}
      onOpen={() => {}}
      onPage={() => {}}
      onSelectMatching={() => {}}
    />
  )
}

describe('a family set before the name or category changed', () => {
  it('is named in the import preview, in all and at the product', () => {
    render(<ImportPreview portfolioId="p" preview={preview(1)} />)
    expect(screen.getByLabelText('Families kept').textContent).toContain(
      'One product gets a new name or category and keeps its family.'
    )
    expect(screen.getByText('keeps its family: Shampoo')).toBeTruthy()
  })

  it('goes unmentioned when no product with a family changes its name or category', () => {
    render(<ImportPreview portfolioId="p" preview={preview(0)} />)
    expect(screen.queryByLabelText('Families kept')).toBeNull()
  })

  it('is marked in the product table with what the product was', () => {
    table({ name: 'Shampoo Mild', category: ['Hair care', 'Shampoo'] })
    expect(screen.getByText('check').getAttribute('title')).toContain(
      'when the product was “Shampoo Mild” in Hair care › Shampoo'
    )
  })

  it('carries no mark otherwise', () => {
    table(null)
    expect(screen.queryByText('check')).toBeNull()
  })

  it('is said at the outdated model, and at no other', () => {
    const item = { product_id: 'x', key: 'A-1', name: 'Conditioner Mild', family: 'Shampoo', state: 'stale' }
    const show = (over: object): JSX.Element => (
      <ul>
        <ReviewItem item={{ ...item, ...over } as unknown as Item} onOpen={() => {}} />
      </ul>
    )
    const { rerender } = render(show({ family_behind: true }))
    expect(screen.getByText(/changed since its family “Shampoo” was set/)).toBeTruthy()
    rerender(show({ family_behind: false }))
    expect(screen.queryByText(/was set/)).toBeNull()
  })

  it('is counted at the draft that would update the models', async () => {
    const B = '/api/v1/orchestration'
    const order = {
      id: 'wo1',
      portfolio_id: 'pf',
      title: 'Product data updated',
      origin: 'resync',
      state: 'draft',
      selection: 'source_changed',
      intent: '',
      plan: null,
      ambiguous: 'agent',
      dry_run: {},
      dry_run_current: false,
      run_id: null,
      runs: [],
      targets: [],
      targets_total: 0,
      answered_waiting: 0,
      family_behind: 2,
      counts: { verdict: {}, outcome: {} }
    }
    renderWithPrism(
      <WorkOrdersTab portfolioId="pf" onOpenRuns={() => {}} onOpenEntry={() => {}} onConfirm={() => {}} />,
      {
        routes: {
          [`GET ${B}/portfolios/pf/work-orders`]: [{ ...order, run_state: null, targets: 0 }],
          [`GET ${B}/work-orders/wo1`]: order,
          [`GET ${B}/portfolios/pf/selection`]: {
            counts: { match: 0, no: 0, unknown: 0 },
            matches: [],
            unknown: []
          }
        },
        overrides: { orchestration: { estimateProposals: async () => null } }
      }
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Open the work order Product data updated' }))
    expect((await screen.findByLabelText('Families to check')).textContent).toContain(
      '2 products of this portfolio with changed data have a new name or category'
    )
  })
})
