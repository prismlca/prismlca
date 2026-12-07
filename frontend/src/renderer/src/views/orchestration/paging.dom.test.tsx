import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import { renderWithPrism } from '../../test/render'
import type { ProductRow } from './api'
import Pager from './Pager'
import ProductTable from './ProductTable'
import RunTasks from './RunTasks'

/**
 * Long tables of the orchestration pages show one page at a time: the pager says which rows of how many are
 * shown and moves page by page; the run's products are read a page at a time for the group asked for; the
 * product table checks the products of its page, and offers every product of the filter beyond it.
 */
const B = '/api/v1/orchestration'

describe('the pager', () => {
  it('says which rows are shown and moves a page at a time', () => {
    const onPage = vi.fn()
    const { rerender } = render(<Pager offset={0} limit={100} total={1234} what="products" onPage={onPage} />)
    const nav = screen.getByRole('navigation', { name: 'Pages of products' })
    expect(nav.textContent).toContain('1–100 of 1,234 products')
    expect(
      (within(nav).getByRole('button', { name: 'Previous page of products' }) as HTMLButtonElement).disabled
    ).toBe(true)
    fireEvent.click(within(nav).getByRole('button', { name: 'Next page of products' }))
    expect(onPage).toHaveBeenLastCalledWith(100)

    rerender(<Pager offset={1200} limit={100} total={1234} what="products" onPage={onPage} />)
    expect(screen.getByRole('navigation').textContent).toContain('1,201–1,234 of 1,234')
    expect(
      (screen.getByRole('button', { name: 'Next page of products' }) as HTMLButtonElement).disabled
    ).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Previous page of products' }))
    expect(onPage).toHaveBeenLastCalledWith(1100)
  })

  it('stays out of the way when everything fits on one page', () => {
    render(<Pager offset={0} limit={100} total={40} what="tasks" onPage={() => {}} />)
    expect(screen.queryByRole('navigation')).toBeNull()
  })
})

const task = (n: number, state: string) => ({
  id: `t${n}`,
  product_id: `p${n}`,
  product_name: `Product ${n}`,
  state,
  result: null,
  attempts: 1,
  chat_id: null,
  database: `Product ${n}`,
  binding_state: 'incomplete',
  cost_usd: 0.1,
  note: null
})

describe("the run's products", () => {
  it('reads one page of the group asked for, and the next page on request', async () => {
    const asked: string[] = []
    renderWithPrism(
      <RunTasks
        runId="r1"
        counts={{ finished: 950, needs_attention: 40, queued: 10 }}
        version="v1"
        ended={false}
        onOpen={() => {}}
        onTakeOver={() => {}}
      />,
      {
        routes: {
          [`GET ${B}/runs/r1/tasks`]: (_b: unknown, path: string) => {
            asked.push(path.split('?')[1] ?? '')
            const show = new URLSearchParams(path.split('?')[1]).get('show')
            const offset = Number(new URLSearchParams(path.split('?')[1]).get('offset'))
            const total = show === 'attention' ? 40 : 1000
            const state = show === 'attention' ? 'needs_attention' : 'finished'
            return {
              tasks: Array.from({ length: Math.min(100, total - offset) }, (_, i) => task(offset + i, state)),
              total,
              offset,
              limit: 100
            }
          }
        }
      }
    )
    const table = await screen.findByRole('table', { name: 'Products of the batch run' })
    await waitFor(() => expect(within(table).getAllByRole('row')).toHaveLength(101))
    expect(screen.getByRole('navigation').textContent).toContain('1–100 of 1,000')

    fireEvent.click(screen.getByRole('button', { name: 'Next page of products' }))
    await waitFor(() => expect(within(table).getAllByText('Product 100').length).toBeGreaterThan(0))
    expect(asked.at(-1)).toContain('offset=100')

    // The groups count from the run's states; choosing one starts at its first page.
    fireEvent.click(screen.getByRole('button', { name: 'Need you (40)' }))
    await waitFor(() => expect(asked.at(-1)).toContain('show=attention'))
    expect(asked.at(-1)).toContain('offset=0')
    await waitFor(() => expect(within(table).getAllByRole('row')).toHaveLength(41))
    expect(screen.queryByRole('navigation')).toBeNull()
    expect(screen.queryByRole('button', { name: /^Working/ })).toBeNull() // nothing works: no button
  })
})

const row = (n: number): ProductRow => ({
  id: `p${n}`,
  key: `K${n}`,
  name: `Product ${n}`,
  brand: null,
  category: [],
  mass_net: null,
  volume: null,
  family: 'Shampoo',
  classification: 'confirmed',
  classification_note: null,
  near_duplicate_of: null,
  delivery: 'present',
  node_id: null,
  node_origin: null,
  revisions: 1,
  revised_at: null,
  source: 's1',
  model: null
})

describe('the product table', () => {
  it('checks its page, and offers every product of the filter once the page is checked', () => {
    const rows = [row(1), row(2)]
    const onToggleAll = vi.fn()
    const onSelectMatching = vi.fn()
    const props = {
      rows,
      scores: {},
      total: 1000,
      offset: 0,
      limit: 200,
      openId: null,
      loading: false,
      onToggle: () => {},
      onToggleAll,
      onOpen: () => {},
      onPage: () => {},
      onSelectMatching
    }
    const { rerender } = render(<ProductTable {...props} selected={new Set()} />)
    fireEvent.click(screen.getByRole('checkbox', { name: 'Select all products on this page' }))
    expect(onToggleAll).toHaveBeenCalledWith(true)
    expect(screen.queryByRole('button', { name: /Select all .* matching/ })).toBeNull()

    rerender(<ProductTable {...props} selected={new Set(['p1', 'p2'])} />)
    fireEvent.click(screen.getByRole('button', { name: 'Select all 1,000 matching' }))
    expect(onSelectMatching).toHaveBeenCalled()

    // Every one checked: nothing more to offer.
    rerender(<ProductTable {...props} selected={new Set(Array.from({ length: 1000 }, (_, i) => `x${i}`))} />)
    expect(screen.queryByRole('button', { name: /Select all .* matching/ })).toBeNull()
  })
})
