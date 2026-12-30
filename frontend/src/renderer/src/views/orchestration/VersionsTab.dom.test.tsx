import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { renderWithPrism } from '../../test/render'
import type { ConfirmSpec } from '../ConfirmDialog'
import VersionReminder from './VersionReminder'
import VersionsTab from './VersionsTab'
import { changesOf, copyName, differenceText, nextName, savedVersions } from './versionText'
import type { ComparedResult, ComparedRow } from './versionsApi'

/** The Versions tab: saving, looking at a version that is not today, and comparing without a false difference. */
const GWP = JSON.stringify(['IPCC 2021', 'climate change', 'GWP 100a'])
const AT = '2026-01-03T18:00:00+00:00'
const V1 = {
  id: 'v1',
  name: 'v1_2026',
  note: 'Before the new list',
  created_at: AT,
  program: '0.9.20',
  counts: { 'needs review': 2, 'not built': 1 },
  products: 3,
  models: 2,
  bytes: 9000
}
const LIST = { versions: [V1], models: 2, changed: true }
const result = (more: Partial<ComparedResult>): ComparedResult => ({
  before: 0.5,
  after: 0.75,
  unit: 'kg CO2-Eq',
  difference: 0.25,
  relative: 0.5,
  why: null,
  ...more
})
const row = (name: string, more: Partial<ComparedRow>): ComparedRow => ({
  product_id: name,
  key: name,
  name,
  family: 'Shampoo',
  status: 'both',
  states: ['accepted', 'stale'],
  calculated: ['current', 'current'],
  fields: [],
  model: 'changed',
  results: { [GWP]: result({}) },
  background: null,
  ...more
})
const PRODUCT = {
  product_id: 'p',
  key: 'A-1',
  name: 'Shampoo Mild',
  family: 'Shampoo',
  state: 'needs review',
  model: 'm-mild',
  calculated: 'earlier',
  reference: { amount: 1, unit: 'unit', name: 'filled bottle' },
  results: { [GWP]: { score: 0.5, unit: 'kg CO2-Eq' } },
  why_empty: null,
  delivery: 'present'
}
const PROCESS = {
  code: 'fill',
  name: 'filling',
  product: 'filled bottle',
  unit: 'unit',
  location: 'DE',
  comment: null,
  exchanges: [
    {
      name: 'market for electricity',
      product: null,
      unit: 'kilowatt hour',
      location: 'DE',
      categories: [],
      type: 'technosphere',
      amount: 0.05,
      formula: 'b / 100',
      comment: 'metered',
      database: 'bg'
    }
  ]
}
const COMPARISON = {
  id: 'c',
  sides: [
    { id: 'v1', name: 'v1_2026', at: AT },
    { id: 'today', name: 'Today', at: AT }
  ],
  method_keys: [GWP],
  counts: { products: 3, new: 0, gone: 0, data: 1, models: 2, same: 1 },
  rows: [
    row('Shampoo Mild', { fields: [{ field: 'name', before: 'Mild', after: 'Shampoo Mild' }] }),
    row('Shampoo Kids', {
      results: {
        [GWP]: result({ difference: null, relative: null, why: 'The model changed after it was calculated' })
      }
    })
  ],
  total: 2
}
const BASE = '/api/v1/orchestration'
const ROUTES = {
  [`GET ${BASE}/portfolios/p/versions`]: () => LIST,
  [`GET ${BASE}/versions/progress`]: () => ({ saving: false, done: 0, total: 0 }),
  [`GET ${BASE}/versions/v1`]: () => ({
    ...V1,
    method_keys: [GWP],
    lead: GWP,
    total: 1,
    families: ['Shampoo'],
    withdrawn: ['Buyer note'],
    rows: [PRODUCT]
  }),
  [`GET ${BASE}/versions/v1/products/p`]: () => ({
    ...PRODUCT,
    version: V1,
    method_keys: [GWP],
    fields: { name: 'Shampoo Mild', volume: { value: 0.25, unit: 'l' }, extra: { Price: '2.99' } },
    place: ['Hair care'],
    stale_reason: null,
    accepted_at: null,
    background: { database: 'bg', release: null },
    basis: { profile_revision: 2, functional_unit: null, boundary: 'cradle-to-grave', stages: null },
    assumptions: [{ id: 'A1', statement: 'Cap weighs', value: 3, unit: 'g' }],
    knowledge: [{ id: 'K-0001', version: 1, topic: 'Cap', statement: 'PP' }],
    withdrawn: null,
    content: { model: 'm-mild', processes: [PROCESS], linked: [], parameters: [], research: 0 }
  }),
  [`GET ${BASE}/versions/v1/compare`]: () => COMPARISON,
  [`GET ${BASE}/comparisons/c`]: () => COMPARISON
}

describe('the Versions tab', () => {
  it('saves a version under the suggested name and lists it', async () => {
    const saved = vi.fn(() => ({ ...V1, id: 'v2', name: 'v2_2026', unreadable: [] }))
    renderWithPrism(
      <VersionsTab portfolioId="p" onConfirm={() => undefined} onOpenModel={() => undefined} />,
      {
        routes: { ...ROUTES, [`POST ${BASE}/portfolios/p/versions`]: saved }
      }
    )
    const table = await screen.findByRole('table', { name: 'Saved versions' })
    expect(within(table).getByText('Before the new list')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: /Save version/ }))
    const dialog = screen.getByRole('dialog', { name: 'Save version' })
    expect((within(dialog).getByLabelText('Version name') as HTMLInputElement).value).toMatch(/^v2_\d{4}$/)
    expect(within(dialog).getByText(/its 2 finished models/)).toBeTruthy()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Save version' }))
    await screen.findByText('Saved “v2_2026”.')
    expect(saved).toHaveBeenCalledTimes(1)
  })

  it('asks before it deletes one', async () => {
    const asked: ConfirmSpec[] = []
    renderWithPrism(
      <VersionsTab portfolioId="p" onConfirm={(s) => asked.push(s)} onOpenModel={() => undefined} />,
      { routes: ROUTES }
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Delete version v1_2026' }))
    expect(asked[0].title).toBe('Delete the version “v1_2026”?')
    expect(asked[0].danger).toBe(true)
  })

  it('shows a version as an earlier state, down to the model', async () => {
    renderWithPrism(
      <VersionsTab portfolioId="p" onConfirm={() => undefined} onOpenModel={() => undefined} />,
      { routes: ROUTES }
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Open version v1_2026' }))
    expect(await screen.findByText(/Read-only: shows the portfolio as it was then/)).toBeTruthy()
    expect(screen.getByLabelText('Columns made private since').textContent).toContain('Buyer note')
    expect(screen.getByText('changed after its last calculation')).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Open Shampoo Mild as it was' }))
    const exchanges = await screen.findByRole('table', { name: 'Exchanges of filling' })
    expect(within(exchanges).getByText('= b / 100')).toBeTruthy()
    expect(within(exchanges).getByText('DE · bg')).toBeTruthy()
    expect(screen.getByText('0.25 l')).toBeTruthy()
    expect(screen.getByText(/Read-only/)).toBeTruthy()
  })

  it('opens a model of then as a copy, tried again under the same id, and shows it', async () => {
    const asked: { name: string; birth: string }[] = []
    const answers = [{ error: 'A model named ‘m-mild (v1_2026)’ already exists.' }, { database: 'mild then' }]
    const opened = vi.fn()
    renderWithPrism(<VersionsTab portfolioId="p" onConfirm={() => undefined} onOpenModel={opened} />, {
      routes: ROUTES,
      overrides: {
        orchestration: {
          openVersionCopy: async (r: { name: string; birth: string }) => {
            asked.push(r)
            return answers[asked.length - 1]
          }
        }
      }
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Open version v1_2026' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Open Shampoo Mild as it was' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Open as a copy' }))
    const dialog = screen.getByRole('dialog', { name: 'Open as a copy' })
    expect(within(dialog).getByText(/Calculated again, results can differ/)).toBeTruthy()
    const name = within(dialog).getByLabelText('Name of the copy') as HTMLInputElement
    expect(name.value).toBe('m-mild (v1_2026)')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Open copy' }))
    expect((await within(dialog).findByRole('alert')).textContent).toContain('already exists')
    expect(opened).not.toHaveBeenCalled()
    fireEvent.change(name, { target: { value: ' mild then ' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Open copy' }))
    await waitFor(() => expect(opened).toHaveBeenCalledWith('mild then'))
    expect(asked[1]).toMatchObject({
      versionId: 'v1',
      productId: 'p',
      name: 'mild then',
      birth: asked[0].birth
    })
  })

  it('compares with today and says why a difference is missing', async () => {
    renderWithPrism(
      <VersionsTab portfolioId="p" onConfirm={() => undefined} onOpenModel={() => undefined} />,
      { routes: ROUTES }
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Compare version v1_2026' }))
    const table = await screen.findByRole('table', { name: 'Differences per product' })
    expect(within(table).getByText('+0.25 (+50 %)')).toBeTruthy()
    expect(within(table).getByText('The model changed after it was calculated')).toBeTruthy()
    expect(within(table).getByText('Product name: Mild → Shampoo Mild')).toBeTruthy()
    expect(screen.getByLabelText('What changed').textContent).toContain('2 with a new or changed model')
  })
})

describe('the reminder', () => {
  it('shows while models changed since the last version, and goes once one is saved', async () => {
    renderWithPrism(<VersionReminder portfolioId="p" />, {
      routes: {
        ...ROUTES,
        [`POST ${BASE}/portfolios/p/versions`]: () => ({ ...V1, name: 'v2_2026', unreadable: ['m-x'] })
      }
    })
    expect((await screen.findByRole('note')).textContent).toContain('“v1_2026”')
    fireEvent.click(screen.getByRole('button', { name: /Save version/ }))
    fireEvent.click(
      within(screen.getByRole('dialog', { name: 'Save version' })).getByRole('button', {
        name: 'Save version'
      })
    )
    expect(await screen.findByText(/1 model that could not be read: m-x/)).toBeTruthy()
    expect(screen.queryByRole('note')).toBeNull()
  })

  it.each([
    { ...LIST, changed: false },
    { versions: [], models: 0, changed: false }
  ])('says nothing without a reason', async (list) => {
    const { prism, container } = renderWithPrism(<VersionReminder portfolioId="p" />, {
      routes: { [`GET ${BASE}/portfolios/p/versions`]: () => list }
    })
    await waitFor(() => expect(prism.calls.length).toBeGreaterThan(0))
    expect(container.textContent).toBe('')
  })
})

describe('the wording', () => {
  it('suggests the next number with the year', () => {
    expect(nextName([], 2026)).toBe('v1_2026')
    expect(nextName(['V3 before spring', 'autumn', 'v2_2025'], 2027)).toBe('v4_2027')
  })

  it('suggests a name for a copy that a model can have', () => {
    expect(copyName('Shampoo', 'v1_2026')).toBe('Shampoo (v1_2026)')
    expect(copyName('Shampoo', 'spring 1/2')).toBe('Shampoo (spring 1-2)')
  })

  it('names what else a deleted portfolio takes with it', () => {
    expect([0, 1, 4].map(savedVersions)).toEqual(['', ' and its saved version', ' and its 4 saved versions'])
  })

  it('states a difference only where there is one', () => {
    expect(differenceText(result({ difference: -0.1, relative: -0.2 }))).toBe('−0.1 (−20 %)')
    expect(differenceText(result({ difference: 0, relative: 0 }))).toBe('the same')
    expect(differenceText(result({ difference: 0.1, relative: null }))).toBe('+0.1')
    expect(differenceText(result({ difference: null }))).toBeNull()
  })

  it('says what happened to a product', () => {
    expect(changesOf(row('x', { background: 'ei 3.11 → ei 3.12' }))).toEqual([
      'Model changed',
      'Accepted → Outdated',
      'Another background: ei 3.11 → ei 3.12'
    ])
    expect(changesOf(row('x', { status: 'gone', states: ['accepted', null], model: 'same' }))).toEqual([
      'No longer in the product list'
    ])
    expect(
      changesOf(row('x', { model: 'same', states: ['stale', 'stale'], calculated: ['current', 'earlier'] }))
    ).toEqual(['Changed after its last calculation'])
  })
})
