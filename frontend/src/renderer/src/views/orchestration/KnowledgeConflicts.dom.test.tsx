import { fireEvent, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { renderWithPrism } from '../../test/render'
import KnowledgeBase from './KnowledgeBase'
import { RecheckAnswers } from './RecheckEntries'

/** Contradictions on the Knowledge tab: marked at the entries, counted for the tab, and resolved by a person. */
const B = '/api/v1/orchestration'
const entry = (id: string, topic: string) => ({
  id,
  version: 1,
  state: 'active',
  topic,
  statement: `${topic} holds.`,
  scope: {},
  author: { kind: 'person', label: 'you' },
  family: null,
  seen: true,
  created_at: '2026-12-05T18:00:00Z',
  updated_at: '2026-12-05T18:00:00Z'
})
const model = {
  binding_id: 'b1',
  database: 'Shower Cream',
  product_name: 'Shower Cream 300 ml',
  chat_id: 'chat-1',
  entry: 'K-0009',
  reason: 'One books the truck, the other leaves it out.'
}
const side = (id: string, topic: string) => ({
  name: id,
  label: id,
  version: 1,
  topic,
  statement: `${topic} holds.`
})
const pair = {
  entry: side('K-0009', 'Truck'),
  other: side('K-0005', 'Factory gate'),
  models: [model],
  model_count: 3,
  note: null
}
const withProfile = {
  entry: side('K-0009', 'Truck'),
  other: { name: 'profile: boundary', label: 'profile: system boundary', value: 'cradle-to-gate' },
  models: [model],
  model_count: 1,
  note: 'The truck counts.'
}

function mount(conflicts: unknown[]) {
  let open = conflicts
  const settle = vi.fn((_body: unknown) => {
    open = open.slice(1)
    return { models: 3 }
  })
  const onConflicts = vi.fn()
  const onOpenProfile = vi.fn()
  renderWithPrism(
    <KnowledgeBase
      portfolioId="pf"
      onGoToChat={() => {}}
      onConflicts={onConflicts}
      onOpenProfile={onOpenProfile}
    />,
    {
      routes: {
        [`GET ${B}/portfolios/pf/knowledge`]: {
          entries: [entry('K-0005', 'Factory gate'), entry('K-0009', 'Truck'), entry('K-0011', 'Cap')],
          total: 3,
          unseen: 0,
          offset: 0,
          limit: 200
        },
        [`GET ${B}/portfolios/pf/knowledge-conflicts`]: () => ({ conflicts: open }),
        [`POST ${B}/portfolios/pf/knowledge-conflicts/settle`]: settle
      }
    }
  )
  return { settle, onConflicts, onOpenProfile }
}

describe('contradictions in the knowledge base', () => {
  it('shows both sides with the models that named them, marks the entries, and settles with a note', async () => {
    const { settle, onConflicts } = mount([pair])
    const box = await screen.findByRole('group', { name: 'Contradiction between K-0009 and K-0005' })
    expect(box.textContent).toContain('3 models could not follow both')
    expect(box.textContent).toContain('One books the truck, the other leaves it out.')
    expect(box.textContent).toContain('and 2 more')
    const table = await screen.findByRole('table', { name: 'Knowledge entries' })
    expect(within(table).getByText('Contradicts K-0005')).toBeTruthy()
    expect(within(table).getByText('Contradicts K-0009')).toBeTruthy()
    expect(within(table).getAllByText(/^Contradicts/)).toHaveLength(2)

    fireEvent.click(within(box).getByRole('button', { name: 'Both hold: K-0009 and K-0005' }))
    fireEvent.click(within(box).getByRole('button', { name: 'Save note' }))
    expect(settle).not.toHaveBeenCalled() // without a note there is nothing to hand the models
    fireEvent.change(within(box).getByLabelText('How K-0009 and K-0005 go together'), {
      target: { value: 'K-0005 for pouches.' }
    })
    fireEvent.click(within(box).getByRole('button', { name: 'Save note' }))
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Contradictions' })).toBeNull())
    expect(settle.mock.calls[0][0]).toEqual({ entry: 'K-0009', other: 'K-0005', note: 'K-0005 for pouches.' })
    expect(onConflicts.mock.calls.map((c) => c[0])).toEqual([1, 0])
  })

  it('reads the contradictions again when the fixed rules beside it were changed', async () => {
    let open: unknown[] = [pair]
    const routes = {
      [`GET ${B}/portfolios/pf/knowledge`]: { entries: [], total: 0, unseen: 0, offset: 0, limit: 200 },
      [`GET ${B}/portfolios/pf/knowledge-conflicts`]: () => ({ conflicts: open })
    }
    const { rerender } = renderWithPrism(
      <KnowledgeBase portfolioId="pf" onGoToChat={() => {}} rulesWritten={0} />,
      { routes }
    )
    await screen.findByRole('region', { name: 'Contradictions' })
    open = []
    rerender(<KnowledgeBase portfolioId="pf" onGoToChat={() => {}} rulesWritten={1} />)
    await waitFor(() => expect(screen.queryByRole('region', { name: 'Contradictions' })).toBeNull())
  })

  it('names a profile setting with its value, the way to it, and the note it was named in spite of', async () => {
    const { onOpenProfile } = mount([withProfile])
    const box = await screen.findByRole('group', {
      name: 'Contradiction between K-0009 and profile: system boundary'
    })
    expect(box.textContent).toContain('Profile: system boundary: cradle-to-gate')
    expect(box.textContent).toContain('Named again in spite of your note: The truck counts.')
    fireEvent.click(within(box).getByRole('button', { name: 'Open the profile' }))
    expect(onOpenProfile).toHaveBeenCalled()
  })

  it('says in a work order which answers wait for a contradiction and which are only unclear', () => {
    renderWithPrism(
      <RecheckAnswers
        answers={[
          { id: 'K-0009', version: 1, result: 'unclear', conflicts_with: ['K-0005'], reason: 'Truck.' },
          { id: 'K-0011', version: 1, result: 'unclear', conflicts_with: [], reason: 'No cap data.' }
        ]}
      />,
      { routes: {} }
    )
    const items = screen.getAllByRole('listitem').map((li) => li.textContent)
    expect(items[0]).toContain('unclear, contradicts K-0005')
    expect(items[1]).toBe('K-0011: unclear, still open — No cap data.')
  })
})
