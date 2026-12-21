import { describe, expect, it, vi } from 'vitest'
import { act, fireEvent, screen, waitFor, within } from '@testing-library/react'

import { renderWithPrism } from '../../test/render'
import { backQuestion } from './backToReview'
import ReviewQueue from './ReviewQueue'
import type { ReviewItem, ReviewQueue as Queue } from './reviewApi'

/**
 * Outdated models given back to review without a run, from the review queue: the whole group after a question
 * that counts what goes and says why the rest stays, one model at once, or not at all with the reason; back in
 * review they wait in a group of their own that says what changed since a run built them.
 */
const B = '/api/v1/orchestration'

const item = (name: string, extra: Partial<ReviewItem> = {}): ReviewItem => ({
  product_id: `p-${name}`,
  key: name,
  name,
  family: 'Shampoo',
  binding_id: `b-${name}`,
  model: name,
  state: 'stale',
  kind: 'published',
  priority: 20,
  light: 'yellow',
  reasons: [],
  self_score: 70,
  self_reason: null,
  summary: null,
  stale_reason: 'The profile changed: indicators.',
  chat_id: null,
  note: null,
  lead_result: null,
  per_quantity: null,
  supplier: null,
  reference_check: null,
  accepted_at: null,
  ...extra
})

const queue = (groups: Partial<Queue['groups']>): Queue => {
  const all = {
    back: [],
    red: [],
    odd: [],
    references: [],
    sample: [],
    yellow: [],
    deferred: [],
    stale: [],
    ...groups
  }
  const counts = Object.fromEntries(Object.entries(all).map(([k, v]) => [k, v.length])) as Queue['counts']
  return {
    thresholds: { red: 60, yellow: 25 },
    lead: null,
    groups: all,
    decisions: [],
    pilots: [],
    green_waiting: [],
    counts: { ...counts, decisions: 0, pilots: 0, waiting: all.back.length, green: 0 }
  }
}

function mount(q: Queue, preview: (path: string) => unknown) {
  const backToReview = vi.fn(async () => ({ runId: 'r-back' }))
  const seen: string[] = []
  renderWithPrism(<ReviewQueue portfolioId="pf" onGoToChat={vi.fn()} onOpenRuns={vi.fn()} />, {
    routes: {
      [`GET ${B}/portfolios/pf/review`]: q,
      [`GET ${B}/portfolios/pf/back-to-review`]: (_body: unknown, path: string) => {
        seen.push(path)
        return preview(path)
      }
    },
    overrides: { orchestration: { backToReview } }
  })
  return { backToReview, seen }
}

describe('sending outdated models back to review', () => {
  it('asks with the counts and the reasons, then starts the run for the whole group', async () => {
    const { backToReview, seen } = mount(
      queue({ stale: [item('Shampoo Mild'), item('Shampoo Kids')] }),
      () => ({
        back: 2,
        stay: 1,
        why: [{ reason: 'the profile changed: system boundary', models: 1 }]
      })
    )
    fireEvent.click(await screen.findByRole('button', { name: 'Send outdated models back to review' }))
    const dialog = await screen.findByRole('dialog')
    expect(within(dialog).getByText('Send 2 models back to review?')).toBeTruthy()
    expect(dialog.textContent).toContain(
      '1 model stays outdated, because only a new run answers what changed: the profile changed: system boundary (1).'
    )
    expect(dialog.textContent).toContain('“Accept all green” leaves them out.')
    expect(seen).toEqual([`${B}/portfolios/pf/back-to-review`])
    fireEvent.click(within(dialog).getByRole('button', { name: 'Send 2 back' }))
    await waitFor(() => expect(backToReview).toHaveBeenCalledWith('pf', null))
    expect(
      await screen.findByText('2 models calculated again for review: follow the run on the Runs tab.')
    ).toBeTruthy()
  })

  it('sends one model back at once, and says why when it cannot go', async () => {
    let answer = { back: 1, stay: 0, why: [] as Array<{ reason: string; models: number }> }
    const { backToReview, seen } = mount(queue({ stale: [item('Shampoo Mild')] }), () => answer)
    fireEvent.click(await screen.findByRole('button', { name: 'Send Shampoo Mild back to review' }))
    await waitFor(() => expect(backToReview).toHaveBeenCalledWith('pf', ['b-Shampoo Mild']))
    expect(seen[0]).toBe(`${B}/portfolios/pf/back-to-review?ids=b-Shampoo+Mild`)
    answer = { back: 0, stay: 1, why: [{ reason: 'the product data changed', models: 1 }] }
    fireEvent.click(await screen.findByRole('button', { name: 'Send Shampoo Mild back to review' }))
    expect(
      await screen.findByText('Not back without a run: the product data changed. A new run rebuilds it.')
    ).toBeTruthy()
    expect(backToReview).toHaveBeenCalledTimes(1)
  })

  it('offers no way back where only a new run answers what changed, and says so on the row', async () => {
    const why = 'the knowledge entry it used changed: K-0008'
    const run = (name: string): ReviewItem => item(name, { needs_run: [why] })
    mount(queue({ stale: [run('Shampoo Mild')] }), () => ({}))
    const group = await screen.findByRole('region', { name: 'Outdated' })
    expect(within(group).getByText(`Only a new run brings it back to review: ${why}.`)).toBeTruthy()
    expect(within(group).queryByRole('button', { name: /back to review/ })).toBeNull()
    expect(within(group).queryByRole('button', { name: 'Send outdated models back to review' })).toBeNull()
  })

  it('says a model a run still holds waits for that run, not for a new one', async () => {
    mount(queue({ stale: [item('Shampoo Mild', { needs_run: [], held_by_run: true })] }), () => ({}))
    const group = await screen.findByRole('region', { name: 'Outdated' })
    expect(within(group).getByText(/A run that has not ended holds it/)).toBeTruthy()
    expect(within(group).queryByText(/Only a new run/)).toBeNull()
    expect(within(group).queryByRole('button', { name: 'Send Shampoo Mild back to review' })).toBeNull()
    // The group's question then says why it stays.
    expect(within(group).getByRole('button', { name: 'Send outdated models back to review' })).toBeTruthy()
  })

  it('keeps the way back for the group while one of its models can go', async () => {
    const run = item('Shampoo Kids', { needs_run: ['the product data changed'] })
    mount(queue({ stale: [item('Shampoo Mild', { needs_run: [] }), run] }), () => ({}))
    const group = await screen.findByRole('region', { name: 'Outdated' })
    expect(within(group).getByRole('button', { name: 'Send outdated models back to review' })).toBeTruthy()
    expect(within(group).getByRole('button', { name: 'Send Shampoo Mild back to review' })).toBeTruthy()
    expect(within(group).queryByRole('button', { name: 'Send Shampoo Kids back to review' })).toBeNull()
  })

  it('shows a model back without a run first, with what changed since its build', async () => {
    const after = {
      at: '2026-12-08T18:00:00Z',
      run_id: 'r',
      task_id: 't',
      changes: ['indicators added: Water use']
    }
    mount(
      queue({
        back: [item('Shampoo Mild', { state: 'needs_review', stale_reason: null, after_build: after })]
      }),
      () => ({})
    )
    const group = await screen.findByRole('region', { name: 'Back without a run' })
    expect(
      within(group).getByText(
        'Back without a run: indicators added: Water use. Its last AI review saw the model before.'
      )
    ).toBeTruthy()
    expect(within(group).queryByRole('button', { name: /back to review/ })).toBeNull()
  })

  it('follows the run while it is open: the model shows back in review without leaving the tab', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      let reply = queue({ stale: [item('Shampoo Mild')] })
      let step: () => void = () => undefined
      const reads = vi.fn()
      renderWithPrism(<ReviewQueue portfolioId="pf" onGoToChat={vi.fn()} onOpenRuns={vi.fn()} />, {
        routes: {
          [`GET ${B}/portfolios/pf/review`]: () => {
            reads()
            return reply
          }
        },
        overrides: {
          orchestration: {
            onRunChanged: (fn: () => void) => {
              step = fn
              return () => undefined
            }
          }
        }
      })
      await screen.findByRole('region', { name: 'Outdated' })
      reply = queue({ back: [item('Shampoo Mild', { state: 'needs_review', stale_reason: null })] })
      act(() => {
        step()
        step()
      })
      await act(async () => {
        vi.advanceTimersByTime(2000)
      })
      expect(await screen.findByRole('region', { name: 'Back without a run' })).toBeTruthy()
      expect(reads).toHaveBeenCalledTimes(2) // two steps of the run, one read
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('the queue while a run moves on', () => {
  it('keeps the page a person is on, and reads it again', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const many = Array.from({ length: 60 }, (_, i) => item(`Model ${i}`))
      const first = queue({ stale: many.slice(0, 50) })
      first.counts.stale = 60
      const asked: string[] = []
      let step: () => void = () => undefined
      renderWithPrism(<ReviewQueue portfolioId="pf" onGoToChat={vi.fn()} onOpenRuns={vi.fn()} />, {
        routes: {
          [`GET ${B}/portfolios/pf/review`]: (_body: unknown, path: string) => {
            asked.push(path)
            if (!path.includes('offset=50')) return first
            const rest = queue({ stale: many.slice(50) })
            rest.counts.stale = 60
            return rest
          }
        },
        overrides: {
          orchestration: {
            onRunChanged: (fn: () => void) => {
              step = fn
              return () => undefined
            }
          }
        }
      })
      fireEvent.click(await screen.findByRole('button', { name: 'Next page of outdated' }))
      expect(await screen.findByText('Model 55')).toBeTruthy()
      act(() => step())
      await act(async () => {
        vi.advanceTimersByTime(2000)
      })
      await waitFor(() => expect(asked.filter((p) => p.includes('offset=50')).length).toBe(2))
      expect(screen.getByText('Model 55')).toBeTruthy()
      expect(screen.queryByText('Model 5')).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('the question', () => {
  it('speaks of one model in the singular and leaves out the others when none stays', () => {
    const q = backQuestion({ back: 1, stay: 0, why: [] })
    expect(q.title).toBe('Send 1 model back to review?')
    expect(q.message.startsWith('It is calculated again as it is, without AI')).toBe(true)
    expect(q.message).not.toContain('stay outdated')
    expect(q.confirmLabel).toBe('Send 1 back')
  })
})
