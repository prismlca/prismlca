import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'

import { renderWithPrism } from '../../test/render'
import ReviewQueue from './ReviewQueue'
import type { DecisionGroup, ReviewQueue as Queue } from './reviewApi'

/**
 * Products their workers reported in the wrong family wait in the review queue as one card: each worker's
 * reason, and the answer — moved to the family named, to another one, or kept where they are — never a text.
 */
const B = '/api/v1/orchestration'

const report: DecisionGroup = {
  group_id: 'D-7',
  question: 'Does it belong to “Hand soap” rather than to “Shampoo”?',
  family: 'Shampoo',
  affects: [],
  consequences: [],
  options: [],
  info_needed: [],
  products: [
    { id: 'p1', key: 'S-1', name: 'Soap Pump Lemon' },
    { id: 'p2', key: 'S-2', name: 'Soap Pump Mint' }
  ],
  product_count: 2,
  needs: ['D-7', 'D-8'],
  runs: 1,
  report: {
    from: 'Shampoo',
    to: 'Hand soap',
    reasons: [
      { product_id: 'p1', reason: 'A pump soap for hands, not a shampoo.' },
      { product_id: 'p2', reason: 'Hand soap: no hair care ingredients.' }
    ]
  }
}

const queue = (decision: DecisionGroup): Queue => ({
  thresholds: { red: 75, yellow: 25 },
  lead: null,
  groups: { back: [], red: [], odd: [], references: [], sample: [], yellow: [], deferred: [], stale: [] },
  decisions: [decision],
  pilots: [],
  green_waiting: [],
  counts: {
    back: 0,
    red: 0,
    odd: 0,
    references: 0,
    sample: 0,
    yellow: 0,
    deferred: 0,
    stale: 0,
    decisions: 1,
    pilots: 0,
    waiting: 0,
    green: 0
  }
})

function mount(decision: DecisionGroup = report) {
  const family = vi.fn((body: unknown) => {
    const b = body as { action: string; family: string }
    return {
      answered: ['D-7', 'D-8'],
      family: b.action === 'keep' ? 'Shampoo' : b.family,
      tasks: []
    }
  })
  const text = vi.fn(() => ({ answered: [], became: 'once', knowledge: null }))
  renderWithPrism(<ReviewQueue portfolioId="pf" onGoToChat={vi.fn()} onOpenRuns={vi.fn()} />, {
    routes: {
      [`GET ${B}/portfolios/pf/review`]: queue(decision),
      [`POST ${B}/portfolios/pf/decisions/D-7/family`]: family,
      [`POST ${B}/portfolios/pf/decisions/D-7/answer`]: text,
      [`GET ${B}/portfolios/pf/families`]: {
        families: [
          { name: 'Shampoo', products: 4 },
          { name: 'Hand soap', products: 3 },
          { name: 'Shower gel', products: 2 }
        ]
      }
    }
  })
  return { family, text }
}

describe('a family report in the review queue', () => {
  it('shows every worker’s reason and moves the products to the family they named', async () => {
    const { family, text } = mount()
    const card = await screen.findByRole('group', { name: 'Family report D-7' })
    expect(card.textContent).toContain('Soap Pump Lemon: A pump soap for hands, not a shampoo.')
    expect(card.textContent).toContain('Soap Pump Mint: Hand soap: no hair care ingredients.')
    expect(card.textContent).toContain('their models were deleted')
    expect(within(card).queryByRole('textbox', { name: 'Answer to D-7' })).toBeNull()
    fireEvent.click(within(card).getByRole('button', { name: 'Move D-7 to Hand soap' }))
    await waitFor(() =>
      expect(family).toHaveBeenCalledWith({ action: 'move', family: 'Hand soap' }, expect.anything())
    )
    expect(await screen.findByText('D-7: 2 products moved to “Hand soap”.')).toBeTruthy()
    expect(text).not.toHaveBeenCalled()
  })

  it('moves them to a family a person picks instead, or keeps them where they are', async () => {
    const { family } = mount()
    const card = await screen.findByRole('group', { name: 'Family report D-7' })
    const move = within(card).getByRole('button', {
      name: 'Move D-7 to the other family'
    }) as HTMLButtonElement
    expect(move.disabled).toBe(true)
    const other = within(card).getByRole('combobox', { name: 'Other family for D-7' })
    fireEvent.focus(other)
    await waitFor(() =>
      expect([...card.querySelectorAll('datalist option')].map((o) => o.getAttribute('value'))).toEqual([
        'Hand soap',
        'Shower gel'
      ])
    )
    fireEvent.change(other, { target: { value: ' Shower gel ' } })
    fireEvent.click(move)
    await waitFor(() =>
      expect(family).toHaveBeenCalledWith({ action: 'move', family: 'Shower gel' }, expect.anything())
    )
    fireEvent.click(within(card).getByRole('button', { name: 'Keep D-7 in Shampoo' }))
    await waitFor(() =>
      expect(family).toHaveBeenCalledWith({ action: 'keep', family: '' }, expect.anything())
    )
    expect(await screen.findByText('D-7: 2 products kept in “Shampoo”.')).toBeTruthy()
  })

  it('offers no family of its own to move to when the workers found none that fits', async () => {
    mount({
      ...report,
      product_count: 1,
      products: [report.products[0]],
      report: { ...report.report!, to: null }
    })
    const card = await screen.findByRole('group', { name: 'Family report D-7' })
    expect(card.textContent).toContain(
      '1 product from “Shampoo” waits; its model was deleted, and it is built again'
    )
    expect(within(card).queryByRole('button', { name: /^Move D-7 to Hand soap/ })).toBeNull()
    expect(within(card).getByRole('combobox', { name: 'Other family for D-7' })).toBeTruthy()
  })
})
