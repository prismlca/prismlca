import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'

import { renderWithPrism } from '../../test/render'
import KnowledgeBase from './KnowledgeBase'
import { filterString } from './workOrderApi'

/**
 * The knowledge base on the Knowledge tab: its entries, the followers' new ones in a group of their own
 * until marked as seen, an entry with its history and the models that used it, and a correction that
 * names the version it read and answers with the models built on an older one — each opens with its chat.
 */
const B = '/api/v1/orchestration'
/** One page of entries as the backend answers it. */
const page = (entries: unknown[]) => ({ entries, total: entries.length, offset: 0, limit: 200 })

/** A person's entry for one family: nothing to sort. */
const families = { list: [], fixed: true, by_worker: false }
const entry = (id: string, extra: Record<string, unknown> = {}) => ({
  id,
  version: 1,
  state: 'active',
  topic: 'Bottle material',
  statement: 'Shampoo bottles are HDPE.',
  scope: { family: 'Shampoo' },
  key: null,
  value: null,
  unit: null,
  estimated: true,
  basis: 'Typical for the category.',
  author: { kind: 'worker', role: 'pilot', label: 'pilot · Shampoo Repair' },
  family: 'Shampoo',
  seen: true,
  uses: 2,
  created_at: '2026-12-05T18:00:00Z',
  updated_at: '2026-12-05T18:00:00Z',
  ...extra
})

const fresh = entry('K-0002', {
  topic: 'Cap material',
  statement: 'Caps are PP.',
  seen: false,
  author: { kind: 'worker', role: 'follower', label: 'follower · Shampoo Volume' }
})

const model = {
  binding_id: 'b1',
  database: 'Shampoo Repair',
  state: 'stale',
  version: 1,
  inherited: 0,
  product_name: 'Shampoo Repair',
  chat_id: 'chat-1'
}

function mount() {
  const replace = vi.fn((body: unknown, _path: string) => ({
    entry: { ...entry('K-0001'), version: 2, ...(body as { entry: object }).entry },
    affected: [model]
  }))
  const seen = vi.fn((_body: unknown, _path: string) => ({ seen: 1 }))
  const onGoToChat = vi.fn()
  const onWorkOrder = vi.fn()
  renderWithPrism(<KnowledgeBase portfolioId="pf" onGoToChat={onGoToChat} onWorkOrder={onWorkOrder} />, {
    routes: {
      [`GET ${B}/portfolios/pf/knowledge-conflicts`]: { conflicts: [] },
      [`GET ${B}/portfolios/pf/knowledge`]: (_b: unknown, path: string) => ({
        ...page(path.includes('group=unseen') ? [fresh] : [entry('K-0001'), fresh]),
        unseen: 1
      }),
      [`POST ${B}/portfolios/pf/knowledge/seen`]: seen,
      [`GET ${B}/knowledge/K-0001`]: {
        ...entry('K-0001'),
        families,
        history: [{ version: 1, reason: null, created_at: '2026-12-05T18:00:00Z' }],
        models: [{ ...model, state: 'accepted' }]
      },
      [`POST ${B}/knowledge/K-0001/replace`]: replace
    }
  })
  return { replace, seen, onGoToChat, onWorkOrder }
}

describe('the knowledge base', () => {
  it('keeps the followers’ new entries in a group of their own until they are seen', async () => {
    const { seen } = mount()
    const base = await screen.findByRole('region', { name: 'Knowledge base' })
    const table = await within(base).findByRole('table', { name: 'Knowledge entries' })
    expect(within(table).getByRole('button', { name: 'Open knowledge entry K-0001' })).toBeTruthy()
    fireEvent.click(await within(base).findByRole('button', { name: 'Not seen yet (1)' }))
    await waitFor(() =>
      expect(within(base).queryByRole('button', { name: 'Open knowledge entry K-0001' })).toBeNull()
    )
    fireEvent.click(within(base).getByRole('button', { name: 'Mark K-0002 as seen' }))
    await waitFor(() => expect(seen).toHaveBeenCalledWith({ ids: ['K-0002'] }, expect.any(String)))
  })

  it('corrects an entry and names the models built on the old version', async () => {
    const { replace, onGoToChat } = mount()
    const base = await screen.findByRole('region', { name: 'Knowledge base' })
    fireEvent.click(await within(base).findByRole('button', { name: 'Open knowledge entry K-0001' }))
    const panel = await screen.findByRole('region', { name: 'Knowledge entry K-0001' })
    await within(panel).findByText('Shampoo bottles are HDPE.')
    fireEvent.click(within(panel).getByRole('button', { name: 'Correct the entry' }))
    // The topic is what a worker sees first: one that states the old answer has to go with it.
    fireEvent.change(within(panel).getByLabelText('Corrected topic'), {
      target: { value: 'Bottle material: PET' }
    })
    fireEvent.change(within(panel).getByLabelText('Corrected statement'), {
      target: { value: 'Shampoo bottles are PET.' }
    })
    fireEvent.change(within(panel).getByLabelText('Why it was wrong'), {
      target: { value: 'The supplier sheet says PET.' }
    })
    fireEvent.click(within(panel).getByRole('button', { name: 'Save correction' }))
    await waitFor(() => expect(replace).toHaveBeenCalled())
    const sent = replace.mock.calls[0][0] as {
      version: number
      reason: string
      entry: { topic: string; statement: string }
    }
    expect(sent.version).toBe(1)
    expect(sent.reason).toBe('The supplier sheet says PET.')
    expect(sent.entry.topic).toBe('Bottle material: PET')
    expect(sent.entry.statement).toBe('Shampoo bottles are PET.')
    const affected = await within(panel).findByRole('status', { name: 'Models affected' })
    expect(affected.textContent).toContain('1 model used an earlier version')
    fireEvent.click(within(affected).getByRole('button', { name: 'Open the model Shampoo Repair' }))
    expect(onGoToChat).toHaveBeenCalledWith('Shampoo Repair', 'chat-1')
  })

  it('starts a work order over the models that used the entry', async () => {
    const { onWorkOrder } = mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Open knowledge entry K-0001' }))
    const panel = await screen.findByRole('region', { name: 'Knowledge entry K-0001' })
    fireEvent.click(
      await within(panel).findByRole('button', { name: 'New work order for the models that used K-0001' })
    )
    expect(onWorkOrder).toHaveBeenCalledTimes(1)
    const seed = onWorkOrder.mock.calls[0][0] as { title: string; selection: string; intent: string }
    expect(seed.selection).toBe('uses_knowledge("K-0001")')
    expect(seed.title).toBe('Bottle material (K-0001 v1)')
    expect(seed.intent).toContain('now reads: Shampoo bottles are HDPE.')
    // A key with a quote or a backslash stays one string of the filter language.
    expect(filterString('A "1" \\ b')).toBe('"A \\"1\\" \\\\ b"')
  })

  it('says what a pilot’s reviewer objected to in an entry until the entry changes', async () => {
    const objection = {
      version: 1,
      setting: 'Distribution',
      words: 'a 300 km lorry leg',
      reason: '',
      open: true,
      product: 'Shampoo Repair'
    }
    const entries = [
      entry('K-0001', { objection }),
      entry('K-0002', { version: 2, objection: { ...objection, open: false } })
    ]
    renderWithPrism(<KnowledgeBase portfolioId="pf" onGoToChat={vi.fn()} onWorkOrder={vi.fn()} />, {
      routes: {
        [`GET ${B}/portfolios/pf/knowledge-conflicts`]: { conflicts: [] },
        [`GET ${B}/portfolios/pf/knowledge`]: { ...page(entries), unseen: 0 },
        [`GET ${B}/knowledge/K-0001`]: { ...entries[0], history: [], models: [], families },
        [`GET ${B}/knowledge/K-0002`]: { ...entries[1], history: [], models: [], families }
      }
    })
    const table = await screen.findByRole('table', { name: 'Knowledge entries' })
    // One chip: the corrected entry no longer carries it.
    expect(within(table).getAllByText('Breaks Distribution')).toHaveLength(1)
    fireEvent.click(within(table).getByRole('button', { name: 'Open knowledge entry K-0001' }))
    const open = await screen.findByLabelText('Reviewer’s objection to K-0001')
    expect(open.textContent).toContain('v1 breaks “Distribution”: “a 300 km lorry leg”')
    expect(open.textContent).toContain('The pilot left it and gave no reason.')
    fireEvent.click(within(table).getByRole('button', { name: 'Open knowledge entry K-0002' }))
    const changed = await screen.findByLabelText('Reviewer’s objection to K-0002')
    expect(changed.textContent).toContain('Changed since.')
  })

  it('asks for a reason before it corrects', async () => {
    const { replace } = mount()
    fireEvent.click(await screen.findByRole('button', { name: 'Open knowledge entry K-0001' }))
    const panel = await screen.findByRole('region', { name: 'Knowledge entry K-0001' })
    fireEvent.click(await within(panel).findByRole('button', { name: 'Correct the entry' }))
    fireEvent.click(within(panel).getByRole('button', { name: 'Save correction' }))
    expect(await within(panel).findByText(/Say why, in a sentence/)).toBeTruthy()
    expect(replace).not.toHaveBeenCalled()
  })
  it('shows the entry opened last, though an earlier one answers late', async () => {
    let late: (v: unknown) => void = () => {}
    const replace = vi.fn((_body: unknown, _path: string) => ({ entry: fresh, affected: [] }))
    renderWithPrism(<KnowledgeBase portfolioId="pf" onGoToChat={() => {}} />, {
      routes: {
        [`GET ${B}/portfolios/pf/knowledge-conflicts`]: { conflicts: [] },
        [`GET ${B}/portfolios/pf/knowledge`]: { ...page([entry('K-0001'), fresh]), unseen: 1 },
        [`GET ${B}/knowledge/K-0001`]: () => new Promise((r) => (late = r)),
        [`GET ${B}/knowledge/K-0002`]: { ...fresh, version: 3, history: [], models: [], families },
        [`POST ${B}/knowledge/K-0002/replace`]: replace
      }
    })
    fireEvent.click(await screen.findByRole('button', { name: 'Open knowledge entry K-0001' }))
    fireEvent.click(screen.getByRole('button', { name: 'Open knowledge entry K-0002' }))
    const panel = await screen.findByRole('region', { name: 'Knowledge entry K-0002' })
    await within(panel).findByText('Caps are PP.')
    late({ ...entry('K-0001'), history: [], models: [], families })
    await new Promise((r) => setTimeout(r, 0))
    expect(within(panel).queryByText('Shampoo bottles are HDPE.')).toBeNull()
    fireEvent.click(within(panel).getByRole('button', { name: 'Withdraw the entry' }))
    fireEvent.change(within(panel).getByLabelText('Why it no longer holds'), { target: { value: 'Gone.' } })
    expect(within(panel).getByText('Caps are PP.')).toBeTruthy()
  })
})
