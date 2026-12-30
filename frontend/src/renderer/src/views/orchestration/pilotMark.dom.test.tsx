import { describe, expect, it } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import { renderWithPrism } from '../../test/render'
import type { PilotMark, Portfolio } from './api'
import PortfolioTab from './PortfolioTab'
import ResultsTab from './ResultsTab'
import type { ReviewItem as Item } from './reviewApi'
import ReviewItem from './ReviewItem'

/** A model built as its family's pilot is marked beside the product's name, on the three tabs that list products. */
const B = '/api/v1/orchestration/portfolios/pf'
const mark: PilotMark = { family: 'Shampoo', run: 'First run', why: 'The most complete data of its family.' }
const TITLE = 'Built as the pilot of “Shampoo” in the run “First run”. The most complete data of its family.'

const product = (id: string, name: string, pilot: PilotMark | null): object => ({
  id,
  key: id,
  name,
  category: [],
  family: 'Shampoo',
  classification: 'confirmed',
  delivery: 'present',
  model: { database: `${name} model`, state: 'needs_review' },
  pilot
})

describe('the mark of a pilot', () => {
  it('stands in the product table, and "Pilots only" filters the list and "select all matching"', async () => {
    const asked: string[] = []
    const all = [product('p1', 'Mild', mark), product('p2', 'Kids', null)]
    const list = (path: string): object => {
      asked.push(path)
      const only = path.includes('pilots=true')
      if (path.includes('ids_only')) return { total: 2, ids: ['p1', 'p9'] }
      return { total: 2, offset: 0, products: only ? all.slice(0, 1) : all }
    }
    const portfolio = {
      id: 'pf',
      name: 'Care',
      products: 2,
      missing: 0,
      classification: { pending: 0, proposed: 0, confirmed: 2, unclassifiable: 0 },
      sources: []
    } as unknown as Portfolio
    renderWithPrism(<PortfolioTab portfolio={portfolio} onChanged={() => {}} onOpenRuns={() => {}} />, {
      routes: {
        [`GET ${B}/products`]: (_b: unknown, path: string) => list(path),
        [`GET ${B}/tree`]: { nodes: [], unplaced: 0 }
      }
    })
    const table = await screen.findByRole('table', { name: 'Products' })
    const row = (await within(table).findByText('Mild')).closest('tr')!
    expect(within(row).getByText('Pilot').getAttribute('title')).toBe(TITLE)
    expect(within(table).getAllByText('Pilot')).toHaveLength(1)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Pilots only' }))
    await waitFor(() => expect(within(table).queryByText('Kids')).toBeNull())
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all products on this page' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Select all 2 matching' }))
    await waitFor(() =>
      expect(asked.some((p) => p.includes('ids_only') && p.includes('pilots=true'))).toBe(true)
    )
  })

  it('stands in the results, and at no follower', async () => {
    const row = { family: 'Shampoo', model: null, state: 'not built', values: {}, empty: 'No result.' }
    renderWithPrism(<ResultsTab portfolioId="pf" onGoToChat={() => {}} />, {
      routes: {
        [`GET ${B}/results`]: {
          methods: [],
          method_keys: [],
          families: [],
          lead: null,
          background: '',
          products: 2,
          total: 2,
          rows: [
            { ...row, product_id: 'p1', key: 'p1', name: 'Mild', pilot: mark },
            { ...row, product_id: 'p2', key: 'p2', name: 'Kids', pilot: null }
          ]
        }
      }
    })
    const table = await screen.findByRole('table', { name: 'Results per product' })
    expect(within(table).getByText('Pilot').closest('td')!.textContent).toBe('MildPilot')
  })

  it('stands in the review queue', () => {
    const item = {
      product_id: 'p1',
      key: 'p1',
      name: 'Mild',
      family: 'Shampoo',
      kind: 'published',
      pilot: mark
    }
    render(
      <ul>
        <ReviewItem item={item as unknown as Item} onOpen={() => {}} />
      </ul>
    )
    expect(screen.getByText('Pilot').getAttribute('title')).toBe(TITLE)
  })
})
