// @vitest-environment jsdom
/** Sorting entries by family on the page: nothing goes out before the second click, what was left out is listed and
 *  can be put back, and an entry says where it stands with each family. */
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'

const sent: { method: string; path: string; body?: unknown }[] = []
let replies: (method: string, path: string) => unknown
vi.mock('../../lib/api', () => ({
  api: async (method: string, path: string, body?: unknown) => {
    sent.push({ method, path, body })
    return replies(method, path)
  }
}))
const { default: SortingBar } = await import('./SortingBar')
const { default: KeptBackEntries } = await import('./KeptBackEntries')
const { default: EntryFamilies } = await import('./EntryFamilies')
const { scopeText } = await import('./knowledgeApi')

const sortKnowledge = vi.fn(async () => ({ portfolioId: 'p', done: 2, total: 2, spentUsd: 0.01 }))
beforeEach(() => {
  sent.length = 0
  sortKnowledge.mockClear()
  Object.assign(window, {
    prism: {
      orchestration: {
        estimateSorting: async () => ({ entries: 2, modelLabel: 'Small', usd: { low: 0.01, high: 0.03 } }),
        sortKnowledge,
        stopSorting: vi.fn(),
        onSortingProgress: () => () => undefined
      }
    }
  })
})
afterEach(cleanup)

it('says what sorting costs first, and asks the model on the confirmation only', async () => {
  replies = () => ({ texts: { 'K-1': {}, 'K-2': {} } })
  const onConfirm = vi.fn()
  const onSorted = vi.fn()
  render(
    <SortingBar portfolioId="p" provider="Acme" onConfirm={onConfirm} onSorted={onSorted} onError={vi.fn()} />
  )
  fireEvent.click(await screen.findByRole('button', { name: 'Sort by family with AI…' }))
  await waitFor(() => expect(onConfirm).toHaveBeenCalled())
  const spec = onConfirm.mock.calls[0][0]
  expect(spec.title).toBe('Sort 2 knowledge entries by family with AI?')
  expect(spec.message).toContain('about $0.01–$0.03; Acme bills you')
  expect(sortKnowledge).not.toHaveBeenCalled()
  replies = () => ({ texts: {} })
  spec.onConfirm()
  await waitFor(() => expect(onSorted).toHaveBeenCalled())
  await waitFor(() => expect(screen.queryByRole('group', { name: 'Sort knowledge by family' })).toBeNull())
})

it('lists what is not checked and puts it back', async () => {
  replies = (method) =>
    method === 'GET'
      ? { entries: [{ id: 'K-1', version: 2, topic: 'Cap', families: ['Soap'], models: 3 }] }
      : { list: [], fixed: false, by_worker: false }
  const onIncluded = vi.fn()
  render(
    <KeptBackEntries portfolioId="p" version={1} disabled={false} onIncluded={onIncluded} onError={vi.fn()} />
  )
  expect(await screen.findByText(/not for Soap · 3 models/)).toBeTruthy()
  // Inside a closed <details>, so found by its label rather than its role.
  fireEvent.click(screen.getByLabelText('Check K-1 in these families after all'))
  await waitFor(() => expect(onIncluded).toHaveBeenCalled())
  expect(sent.at(-1)!.body).toEqual({ version: 2, families: ['Soap'], concerns: true })
})

it('shows where an entry stands with each family, and takes the person at their word', async () => {
  const list = [
    { family: 'Soap', stands: 'no', by: 'ai', reason: 'Bars have no cap.' },
    { family: 'Shampoo', stands: 'home', by: null, reason: null },
    { family: 'Candle', stands: 'unsure', by: 'ai', reason: 'Bars have no cap.' }
  ]
  replies = () => ({ list, fixed: false, by_worker: false })
  const onChanged = vi.fn()
  const entry = { id: 'K-1', version: 1, state: 'active', families: { list, fixed: false, by_worker: false } }
  render(<EntryFamilies entry={entry as never} onChanged={onChanged} onError={vi.fn()} />)
  const box = screen.getByRole('region', { name: 'Families it concerns' })
  expect(box.textContent).toContain('1 of 3, 1 not settled. The model that sorted it: Bars have no cap.')
  fireEvent.click(within(box).getByRole('button', { name: 'Show the families' }))
  expect(within(box).queryByRole('button', { name: 'Leave out Shampoo' })).toBeNull()
  fireEvent.click(within(box).getByRole('button', { name: 'Include Soap' }))
  await waitFor(() => expect(onChanged).toHaveBeenCalled())
  expect(sent[0].body).toEqual({ version: 1, families: ['Soap'], concerns: true })
})

it('says how many families an entry of a worker concerns', () => {
  const scope = { family: 'Soap', material: 'PP' }
  expect(scopeText(scope)).toBe('Soap · material PP')
  expect(scopeText(scope, { concerned: 3, open: 1, of: 9 })).toBe(
    'Soap · 3 of 9 families, 1 open · material PP'
  )
  expect(scopeText({ family: '' }, { concerned: 9, open: 0, of: 9 })).toBe('every family')
})
