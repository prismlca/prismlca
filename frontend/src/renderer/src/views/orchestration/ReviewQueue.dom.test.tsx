import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'

import { renderWithPrism } from '../../test/render'
import ProductReview from './ProductReview'
import ResultsTab from './ResultsTab'
import ReviewQueue from './ReviewQueue'
import { ACCEPT_AT_ONCE, reviewApi, type ReviewItem, type ReviewQueue as Queue } from './reviewApi'

vi.mock('../../lib/download', () => ({ deliverBase64: vi.fn() }))
import { deliverBase64 } from '../../lib/download'

/**
 * The review of a portfolio: the queue groups what asks for a person, one answer settles a decision every
 * waiting product shares, models are accepted one at a time, as a selection or all green ones (each only
 * if it still is what was published, said when not), the thresholds apply when left; the results table
 * says why a product has no result and exports the contract; the product panel shows why a model has its
 * priority and keeps the supplier value.
 */
const B = '/api/v1/orchestration'
const GWP = ['IPCC 2021', 'climate change', 'GWP100']

const item = (name: string, extra: Partial<ReviewItem> = {}): ReviewItem => ({
  product_id: `p-${name}`,
  key: name,
  name,
  family: 'Shampoo',
  binding_id: `b-${name}`,
  model: name,
  state: 'needs_review',
  kind: 'published',
  priority: 40,
  light: 'yellow',
  reasons: [{ signal: 'outlier', points: 40, detail: '12 per l against the family’s median 1.0.' }],
  self_score: 70,
  self_reason: 'Data complete.',
  summary: 'Built from the product data.',
  stale_reason: null,
  chat_id: `chat-${name}`,
  note: null,
  lead_result: { score: 0.25, unit: 'kg CO2-Eq' },
  per_quantity: { value: 1, basis: 'l' },
  supplier: null,
  reference_check: null,
  accepted_at: null,
  ...extra
})

const queue = (extra: Partial<Queue> = {}): Queue => ({
  thresholds: { red: 60, yellow: 25 },
  lead: GWP,
  groups: {
    back: [],
    red: [item('Shampoo Red', { light: 'red', priority: 66, confident_but_odd: true, self_score: 90 })],
    odd: [],
    references: [],
    sample: [item('Shampoo Green', { light: 'green', priority: 5, sampled: 'drawn' })],
    yellow: [item('Shampoo Yellow')],
    deferred: [],
    stale: []
  },
  decisions: [
    {
      group_id: 'D-1',
      question: 'Is the pump PP or HDPE?',
      family: 'Shampoo',
      affects: ['pump'],
      consequences: ['12 % of GWP'],
      options: ['PP', 'HDPE'],
      info_needed: ['supplier sheet'],
      products: [
        { id: 'p1', key: 'S-1', name: 'Shampoo Mild' },
        { id: 'p2', key: 'S-2', name: 'Shampoo Calm' }
      ],
      product_count: 2,
      needs: ['D-1', 'D-2'],
      runs: 1
    }
  ],
  pilots: [{ run_id: 'r1', title: 'Pilots of the range', updated_at: '2026-12-05T18:00:00Z' }],
  green_waiting: ['b-Shampoo Green', 'b-Shampoo Other'],
  counts: {
    back: 0,
    red: 1,
    odd: 0,
    references: 0,
    sample: 1,
    yellow: 1,
    deferred: 0,
    stale: 0,
    decisions: 1,
    pilots: 1,
    waiting: 4,
    green: 2
  },
  ...extra
})

function mount(q: Queue = queue()) {
  const accept = vi.fn((body: unknown, _path: string) => {
    const ids = (body as { binding_ids: string[] }).binding_ids
    return {
      results: ids.map((id, i) =>
        i === 1
          ? {
              binding_id: id,
              accepted: false,
              why: '“Shampoo Other” is outdated: Changed since it was published.'
            }
          : { binding_id: id, accepted: true }
      ),
      accepted: ids.length > 1 ? ids.length - 1 : 1
    }
  })
  const answer = vi.fn((_body: unknown, _path: string) => ({
    answered: ['D-1', 'D-2'],
    became: 'knowledge',
    knowledge: { id: 'K-0009' }
  }))
  const thresholds = vi.fn((body: unknown, _path: string) => ({ thresholds: body }))
  const onGoToChat = vi.fn()
  const onOpenRuns = vi.fn()
  const onCount = vi.fn()
  renderWithPrism(
    <ReviewQueue portfolioId="pf" onGoToChat={onGoToChat} onOpenRuns={onOpenRuns} onCount={onCount} />,
    {
      routes: {
        [`GET ${B}/portfolios/pf/review`]: q,
        [`POST ${B}/portfolios/pf/accept`]: accept,
        [`POST ${B}/portfolios/pf/decisions/D-1/answer`]: answer,
        [`PUT ${B}/portfolios/pf/review-settings`]: thresholds
      }
    }
  )
  return { accept, answer, thresholds, onGoToChat, onOpenRuns, onCount }
}

describe('accepting many', () => {
  it('goes in requests the backend takes, and adds the outcomes up', async () => {
    const sizes: number[] = []
    const accept = vi.fn((body: unknown, _path: string) => {
      const ids = (body as { binding_ids: string[] }).binding_ids
      sizes.push(ids.length)
      return { results: ids.map((id) => ({ binding_id: id, accepted: true })), accepted: ids.length }
    })
    renderWithPrism(<div />, { routes: { [`POST ${B}/portfolios/pf/accept`]: accept } })
    const ids = Array.from({ length: 2 * ACCEPT_AT_ONCE + 37 }, (_, i) => `b-${i}`)
    const heard: number[] = []
    const out = await reviewApi.accept('pf', ids, true, (done) => heard.push(done))
    expect(sizes).toEqual([ACCEPT_AT_ONCE, ACCEPT_AT_ONCE, 37])
    expect(heard).toEqual([0, ACCEPT_AT_ONCE, 2 * ACCEPT_AT_ONCE])
    expect(out.accepted).toBe(ids.length)
    expect(out.results.map((r) => r.binding_id)).toEqual(ids)
  })
})

describe('the review queue', () => {
  it('groups what asks for a person and counts it for the tab', async () => {
    const { onCount, onOpenRuns, onGoToChat } = mount()
    const q = await screen.findByRole('region', { name: 'Review queue' })
    const red = await within(q).findByRole('region', { name: 'Needs a look' })
    expect(within(red).getByText('confident but odd')).toBeTruthy()
    expect(within(q).getByRole('region', { name: 'Sample' })).toBeTruthy()
    expect(within(q).getByRole('region', { name: 'Other yellow models' })).toBeTruthy()
    expect(within(q).queryByRole('region', { name: 'Deferred' })).toBeNull()
    expect(onCount).toHaveBeenCalledWith(4 + 1 + 1)
    fireEvent.click(within(q).getByRole('button', { name: 'Review the pilots' }))
    expect(onOpenRuns).toHaveBeenCalled()
    fireEvent.click(within(red).getByRole('button', { name: 'Open the model Shampoo Red' }))
    expect(onGoToChat).toHaveBeenCalledWith('Shampoo Red', 'chat-Shampoo Red')
    // Why a model has its priority opens on its name.
    fireEvent.click(within(red).getByRole('button', { name: 'Why Shampoo Red has its priority' }))
    expect(within(red).getByRole('list', { name: 'Why this priority' }).textContent).toContain(
      'Outlier in its family'
    )
  })

  it('says what can be done with a product the checks gave up on, and offers no Accept', async () => {
    const gaveUp = item('Shampoo Stuck', {
      kind: 'attention',
      state: null,
      binding_id: null,
      light: 'red',
      note: 'The worker ended without finishing, on every attempt.'
    })
    const base = queue()
    mount(queue({ groups: { ...base.groups, red: [gaveUp] } }))
    const row = await screen.findByRole('listitem', { name: 'Review Shampoo Stuck' })
    expect(row.textContent).toContain('The checks gave up on it, so it cannot be accepted as it stands.')
    expect(row.textContent).toContain('Open shows its model and the worker’s chat, where it stopped.')
    expect(row.textContent).toContain('select it on the Products tab and build it in a new run')
    expect(within(row).queryByRole('button', { name: 'Accept Shampoo Stuck' })).toBeNull()
  })

  it('accepts one, a selection, or all green after asking — and says why one was not', async () => {
    const { accept } = mount()
    const q = await screen.findByRole('region', { name: 'Review queue' })
    fireEvent.click(await within(q).findByRole('button', { name: 'Accept Shampoo Yellow' }))
    await waitFor(() =>
      expect(accept).toHaveBeenCalledWith(
        { binding_ids: ['b-Shampoo Yellow'], only_green: false },
        expect.any(String)
      )
    )
    expect(await within(q).findByText('Accepted.')).toBeTruthy()

    fireEvent.click(within(q).getByRole('checkbox', { name: 'Select Shampoo Yellow for accepting' }))
    fireEvent.click(within(q).getByRole('checkbox', { name: 'Select Shampoo Red for accepting' }))
    fireEvent.click(within(q).getByRole('button', { name: 'Accept selected (2)' }))
    await waitFor(() => expect(accept).toHaveBeenCalledTimes(2))

    fireEvent.click(within(q).getByRole('button', { name: 'Accept all green (2)' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Accept 2' }))
    await waitFor(() =>
      expect(accept).toHaveBeenLastCalledWith(
        { binding_ids: ['b-Shampoo Green', 'b-Shampoo Other'], only_green: true },
        expect.any(String)
      )
    )
    expect(await within(q).findByText('Accepted 1 of 2.')).toBeTruthy()
    expect(within(q).getByText(/“Shampoo Other” is outdated/)).toBeTruthy()
  })

  it('answers a decision once for every product that waits for it', async () => {
    const { answer } = mount()
    const group = await screen.findByRole('group', { name: 'Decision D-1' })
    expect(group.textContent).toContain('Shampoo Mild, Shampoo Calm')
    const send = within(group).getByRole('button', { name: 'Answer D-1' }) as HTMLButtonElement
    expect(send.disabled).toBe(true)
    fireEvent.click(within(group).getByRole('button', { name: 'PP' }))
    fireEvent.click(within(group).getByRole('checkbox', { name: 'Save the answer to D-1 as knowledge' }))
    fireEvent.click(send)
    await waitFor(() =>
      expect(answer).toHaveBeenCalledWith(
        { answer: 'PP', save_as_knowledge: true, verdicts: [] },
        expect.any(String)
      )
    )
    expect(await screen.findByText('D-1 answered for 2 products, saved as K-0009.')).toBeTruthy()
  })

  it('applies the thresholds when a field is left, and puts back what makes no sense', async () => {
    const { thresholds } = mount()
    const line = await screen.findByRole('group', { name: 'Review thresholds' })
    const red = within(line).getByLabelText('Red from') as HTMLInputElement
    fireEvent.change(red, { target: { value: '20' } })
    fireEvent.blur(red)
    expect(red.value).toBe('60')
    expect(thresholds).not.toHaveBeenCalled()
    fireEvent.change(red, { target: { value: '70' } })
    fireEvent.blur(red)
    await waitFor(() => expect(thresholds).toHaveBeenCalledWith({ yellow: 25, red: 70 }, expect.any(String)))
  })
})

describe('the results', () => {
  it('shows each family’s spread, says why a product has no result, and exports', async () => {
    const exported: string[] = []
    renderWithPrism(<ResultsTab portfolioId="pf" onGoToChat={() => {}} />, {
      routes: {
        [`GET ${B}/portfolios/pf/results`]: {
          methods: [GWP],
          method_keys: [JSON.stringify(GWP)],
          lead: GWP,
          background: 'ecoinvent-3.12-cutoff',
          total: 2,
          offset: 0,
          limit: 100,
          products: 2,
          families: [
            {
              family: 'Shampoo',
              products: 2,
              with_result: 1,
              unit: 'kg CO2-Eq',
              per_piece: { n: 1, min: 0.25, median: 0.25, max: 0.25 },
              per_kg: null,
              per_l: { n: 1, min: 1, median: 1, max: 1 }
            },
            {
              family: 'Laundry gel',
              products: 2,
              with_result: 2,
              unit: 'kg CO2-Eq',
              per_piece: { n: 2, min: 0.8, median: 1.9, max: 3 },
              per_kg: null,
              per_l: null,
              per_count: [{ unit: 'Wl', n: 2, min: 0.04, median: 0.05, max: 0.06 }]
            }
          ],
          rows: [
            {
              product_id: 'p1',
              key: 'S-1',
              name: 'Shampoo Mild',
              family: 'Shampoo',
              model: 'Shampoo Mild',
              state: 'accepted',
              light: 'green',
              priority: 5,
              self_score: 80,
              reference: '1 unit Shampoo, sold',
              chat_id: 'c1',
              values: { [JSON.stringify(GWP)]: { score: 0.25, unit: 'kg CO2-Eq', origin: 'accepted' } },
              empty: null
            },
            {
              product_id: 'p2',
              key: 'S-2',
              name: 'Shampoo Calm',
              family: 'Shampoo',
              model: null,
              state: 'not built',
              light: null,
              priority: null,
              self_score: null,
              reference: null,
              chat_id: null,
              values: {},
              empty: 'No result: no model built yet.'
            }
          ]
        },
        [`GET ${B}/portfolios/pf/results/export`]: (_b: unknown, path: string) => {
          exported.push(path)
          return { filename: 'Range results.xlsx', base64: 'AA==', mime: 'application/xlsx' }
        }
      }
    })
    const spread = await screen.findByRole('table', { name: 'Spread per family' })
    expect(spread.textContent).toContain('1 kg CO2-Eq (1 – 1, n = 1)')
    // Contents declared only as a count are compared per counted unit.
    expect(spread.textContent).toContain('0.05 kg CO2-Eq (0.04 – 0.06, n = 2) per Wl')
    const table = screen.getByRole('table', { name: 'Results per product' })
    expect(table.textContent).toContain('0.25 kg CO2-Eq')
    expect(table.textContent).toContain('No result: no model built yet.')
    fireEvent.click(screen.getByRole('button', { name: 'Export XLSX' }))
    await waitFor(() =>
      expect(deliverBase64).toHaveBeenCalledWith('AA==', 'Range results.xlsx', 'application/xlsx')
    )
    expect(exported.at(-1)).toContain('layout=long')
    // One row per product instead: the layout travels with the export.
    fireEvent.change(screen.getByRole('combobox', { name: 'Export layout' }), { target: { value: 'wide' } })
    fireEvent.click(screen.getByRole('button', { name: 'Export CSV' }))
    await waitFor(() => expect(exported.at(-1)).toContain('format=csv&layout=wide'))
  })
})

describe('the product panel’s review', () => {
  it('shows why and the reference checks, accepts, and keeps a supplier value with its source', async () => {
    const setSupplier = vi.fn((body: unknown, _path: string) => ({ supplier: body }))
    const accept = vi.fn(() => ({ results: [{ binding_id: 'b1', accepted: true }], accepted: 1 }))
    const onChanged = vi.fn()
    renderWithPrism(
      <ProductReview
        portfolioId="pf"
        productId="p1"
        methods={[GWP]}
        onChanged={onChanged}
        score={{
          priority: 41,
          light: 'yellow',
          self_score: 90,
          reasons: [
            { signal: 'health', points: 25, detail: '1 error' },
            { signal: 'review', points: 16, detail: 'F1, F2' }
          ],
          binding_id: 'b1',
          state: 'needs_review',
          supplier: null,
          reference_check: {
            literature: {
              kind: 'literature',
              state: 'off',
              detail: '12 kg CO2-Eq per l against 3–5 from 3 studies: off by a factor of 2.4.'
            }
          }
        }}
      />,
      {
        routes: {
          [`PUT ${B}/products/p1/supplier-value`]: setSupplier,
          [`POST ${B}/portfolios/pf/accept`]: accept
        }
      }
    )
    const reasons = screen.getByRole('list', { name: 'Why this priority' })
    expect(reasons.firstElementChild?.textContent).toContain('Model health')
    expect(screen.getByText(/Literature range: 12 kg CO2-Eq per l against 3–5/)).toBeTruthy()
    fireEvent.click(screen.getByRole('button', { name: 'Accept this model' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())

    fireEvent.click(screen.getByRole('button', { name: 'Add a supplier value' }))
    const form = screen.getByRole('group', { name: 'Supplier value entry' })
    fireEvent.change(within(form).getByLabelText('Supplier value'), { target: { value: '0,31' } })
    fireEvent.change(within(form).getByLabelText('Supplier value unit'), { target: { value: 'kg CO2-Eq' } })
    fireEvent.click(within(form).getByRole('button', { name: 'Set the supplier value' }))
    expect(await within(form).findByText('Say where the value comes from.')).toBeTruthy()
    fireEvent.change(within(form).getByLabelText('Supplier value source'), {
      target: { value: 'Supplier PCF, 2024' }
    })
    fireEvent.change(within(form).getByLabelText('Supplier value basis'), { target: { value: 'kg' } })
    fireEvent.click(within(form).getByRole('button', { name: 'Set the supplier value' }))
    await waitFor(() =>
      expect(setSupplier).toHaveBeenCalledWith(
        {
          method: GWP,
          value: 0.31,
          unit: 'kg CO2-Eq',
          per: 'kg',
          tolerance: 1.5,
          boundary: '',
          source: 'Supplier PCF, 2024'
        },
        expect.any(String)
      )
    )
  })
})
