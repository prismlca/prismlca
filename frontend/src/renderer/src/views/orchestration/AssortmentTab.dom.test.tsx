import { readdirSync, readFileSync } from 'node:fs'
import { join } from 'node:path'

import { fireEvent, screen, within } from '@testing-library/react'
import { describe, expect, it } from 'vitest'

import { renderWithPrism } from '../../test/render'
import AssortmentTab from './AssortmentTab'
import type { Sum } from './assortmentApi'
import { footprintText, leftOutText, percentText } from './assortmentText'

/** The Assortment tab: the sum with what it covers, the way down the tree, and why a product is not in it. */
const sum = (footprint: number | null, more: Partial<Sum> = {}): Sum => ({
  footprint,
  share: footprint === null ? null : footprint / 650,
  products: 4,
  counted: 3,
  pieces: 1600,
  pieces_counted: 1300,
  per_money: [{ unit: 'EUR', value: 0.118, products: 3 }],
  per_quantity: [{ unit: 'l', value: 1.8, products: 3 }],
  states: { accepted: 500, 'needs review': 150 },
  reasons: { no_result: 1 },
  ...more
})
const DELIVERY = { file: 'list.xlsx', column: 'Units sold', at: '2026-01-03T18:00:00+00:00' }
const view = (node: string | null, units: typeof DELIVERY | null) => ({
  methods: [['IPCC 2021', 'climate change', 'GWP 100a']],
  method_keys: ['gwp'],
  method: 'gwp',
  unit: 'kg CO2-Eq',
  whole: sum(650),
  here: node ? sum(600, { reasons: {} }) : sum(650),
  path: node ? [{ id: 'hair', name: 'Hair care' }] : [],
  nodes: node ? [] : [{ id: 'hair', name: 'Hair care', is_family: false, ...sum(600) }],
  rows: node
    ? [
        {
          product_id: 'p',
          key: 'A-4',
          name: 'Balm',
          family: null,
          model: null,
          chat_id: null,
          state: 'not built',
          units: 300,
          sales_unit: '',
          per_piece: null,
          footprint: null,
          share: null,
          per_money: [],
          per_quantity: [],
          why: 'No result: no model built yet.'
        }
      ]
    : [],
  total: node ? 1 : 0,
  delisted: 2,
  deliveries: [{ source_id: 's', label: 'list', units, revenue: units, unread: 0 }]
})
const show = (units: typeof DELIVERY | null = DELIVERY) =>
  renderWithPrism(<AssortmentTab portfolioId="pf" onGoToChat={() => {}} />, {
    routes: {
      'GET /api/v1/orchestration/portfolios/pf/assortment?offset=0&limit=100': view(null, units),
      'GET /api/v1/orchestration/portfolios/pf/assortment?offset=0&limit=100&node=hair': view('hair', units)
    }
  })

describe('the Assortment tab', () => {
  it('shows the sum with what it covers, and goes down to a product and back', async () => {
    show()
    const page = await screen.findByRole('region', { name: 'Assortment' })
    expect(page.textContent).toContain('650 kg CO2-Eq')
    expect(page.textContent).toContain('3 of 4')
    expect(page.textContent).toContain('81.3 % of the known pieces sold')
    expect(page.textContent).toContain('Left out: 1 without a result.')
    expect(page.textContent).toContain('list.xlsx, column “Units sold”, imported 2026-01-03')
    expect(page.textContent).toContain('2 products no longer in their list')
    fireEvent.click(screen.getByRole('button', { name: 'Open Hair care' }))
    const products = await screen.findByRole('table', { name: 'Products here' })
    expect(within(products).getByText('No result: no model built yet.')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Whole portfolio' }))
    expect(await screen.findByRole('table', { name: 'Contributions' })).toBeTruthy()
  })

  it('says how to bring units sold in while there are none, and exports nothing', async () => {
    show(null)
    expect(await screen.findByText(/No units sold yet/)).toBeTruthy()
    expect((screen.getByRole('button', { name: 'Export XLSX' }) as HTMLButtonElement).disabled).toBe(true)
  })
})

describe('its figures', () => {
  it('reads thousands of kg as tonnes, and nothing as nothing', () => {
    expect(footprintText(12_412_000, 'kg CO2-Eq')).toBe('12,400 t CO2-Eq')
    expect(footprintText(-650, 'kg CO2-Eq')).toBe('-650 kg CO2-Eq')
    expect(footprintText(5200, 'm3')).toBe('5,200 m3')
    expect(footprintText(null, 'kg CO2-Eq')).toBe('—')
    expect(footprintText(0, 'kg CO2-Eq')).toBe('0 kg CO2-Eq')
    expect([percentText(0.0002), percentText(null), percentText(0.5)]).toEqual(['< 0.1 %', '—', '50 %'])
    expect(leftOutText({})).toBe('')
  })
})

it('is asked for by the page alone: nothing that writes a prompt or answers a tool names it', () => {
  // A contribution divided by the result per piece is the units sold, which no language model may see.
  const main = join(__dirname, '../../../../main')
  const naming = readdirSync(main, { recursive: true, encoding: 'utf8' })
    .filter((f) => f.endsWith('.ts'))
    .filter((f) => /\/assortment\b/.test(readFileSync(join(main, f), 'utf8')))
  expect(naming).toEqual([])
})
