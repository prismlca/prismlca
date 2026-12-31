// @vitest-environment jsdom
/** A worker's concerns: the mark only where there are any, its sentences on hover and focus, and older models. */
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, describe, expect, it, vi } from 'vitest'

import type { ProductRow } from './api'
import PilotRow from './PilotRow'
import type { Family } from './pilotDecisions'
import ProductReview from './ProductReview'
import ProductTable from './ProductTable'
import type { ProductScore, ReviewItem as Item } from './reviewApi'
import ReviewItem from './ReviewItem'
import { ConcernsMark } from './WorkerConcerns'

afterEach(cleanup)

const TWO = ['The delivered volume does not fit the gross mass.', 'Two burn times are stated.']

const score = (extra: Partial<ProductScore>): ProductScore => ({
  priority: 10,
  light: 'green',
  self_score: 62,
  reasons: [],
  binding_id: 'b',
  state: 'needs_review',
  supplier: null,
  reference_check: null,
  ...extra
})

const row = (id: string): ProductRow =>
  ({ id, key: id, name: id, brand: null, family: null, classification: 'confirmed' }) as unknown as ProductRow

function table(onOpen = vi.fn()): typeof onOpen {
  render(
    <ProductTable
      rows={[row('Candle'), row('Soap'), row('Old soap')]}
      scores={{
        Candle: score({ concerns: TWO }),
        Soap: score({ concerns: [] }),
        'Old soap': score({ concerns: null, self_reason: 'The masses are estimates.' })
      }}
      total={3}
      offset={0}
      limit={100}
      selected={new Set()}
      openId={null}
      loading={false}
      onToggle={() => {}}
      onToggleAll={() => {}}
      onOpen={onOpen}
      onPage={() => {}}
      onSelectMatching={() => {}}
    />
  )
  return onOpen
}

const item = (extra: Partial<Item>): Item =>
  ({
    product_id: 'p',
    key: 'p',
    name: 'Candle',
    kind: 'published',
    state: 'needs_review',
    binding_id: 'b',
    light: 'green',
    priority: 10,
    reasons: [],
    self_score: 62,
    summary: 'Built from the product data.',
    ...extra
  }) as Item

describe('the mark of a worker’s concerns', () => {
  it('stands only at the product whose worker named some', () => {
    table()
    expect(screen.getAllByRole('button', { name: /concern/ })).toHaveLength(1)
    const mark = screen.getByRole('button', { name: '2 concerns of the worker about Candle' })
    expect(mark).toHaveProperty('title', '')
    expect(document.getElementById(mark.getAttribute('aria-describedby')!)?.textContent).toBe(TWO.join(' '))
  })

  it('shows the sentences on hover and on keyboard focus, and Escape or leaving closes them', () => {
    table()
    const mark = screen.getByRole('button', { name: /concerns of the worker/ })
    const shown = (): string[] =>
      screen.queryAllByRole('tooltip').flatMap((t) =>
        within(t)
          .getAllByRole('listitem')
          .map((l) => l.textContent ?? '')
      )
    expect(shown()).toEqual([])
    fireEvent.mouseEnter(mark)
    expect(shown()).toEqual(TWO)
    fireEvent.mouseLeave(mark)
    expect(shown()).toEqual([])
    fireEvent.focus(mark)
    expect(shown()).toEqual(TWO)
    fireEvent.keyDown(mark, { key: 'Escape' })
    expect(shown()).toEqual([])
  })

  it('has one panel open at a time, and Escape closes one the pointer opened', () => {
    render(
      <>
        <ConcernsMark concerns={[TWO[0]]} product="Candle" />
        <ConcernsMark concerns={[TWO[1]]} product="Soap" />
      </>
    )
    fireEvent.mouseEnter(screen.getByRole('button', { name: /about Candle/ }))
    fireEvent.focus(screen.getByRole('button', { name: /about Soap/ }))
    expect(screen.getByRole('tooltip').textContent).toBe(TWO[1])
    fireEvent.mouseEnter(screen.getByRole('button', { name: /about Candle/ }))
    expect(screen.getByRole('tooltip').textContent).toBe(TWO[0])
    fireEvent.keyDown(document.body, { key: 'Escape' })
    expect(screen.queryByRole('tooltip')).toBeNull()
  })

  it('leaves a click to the row, which opens the product', () => {
    const onOpen = table()
    fireEvent.click(screen.getByRole('button', { name: /concerns of the worker/ }))
    expect(onOpen).toHaveBeenCalledWith('Candle')
  })
})

describe('the concerns written out', () => {
  it('come before the summary in an opened review item, with the open points after it', () => {
    render(<ReviewItem item={item({ concerns: TWO, open_points: ['Weigh a candle.'] })} onOpen={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'Why Candle has its priority' }))
    const text = screen.getByRole('listitem', { name: 'Review Candle' }).textContent!
    const at = ['No signal added', TWO[1], 'Built from the product data.', 'Weigh a candle.'].map((s) =>
      text.lastIndexOf(s)
    )
    expect(at[1]).toBeLessThan(at[0])
    expect(at[0]).toBeLessThan(at[2])
    expect(at[2]).toBeLessThan(at[3])
  })

  it('give an older model its sentence on the score, without a mark', () => {
    render(
      <ReviewItem
        item={item({ concerns: null, self_reason: 'The masses are estimates.' })}
        onOpen={() => {}}
      />
    )
    expect(screen.queryByRole('button', { name: /concern/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Why Candle has its priority' }))
    expect(screen.getByText('The masses are estimates.')).toBeTruthy()
  })

  it('stand in the product panel', () => {
    render(
      <ProductReview
        portfolioId="f"
        productId="p"
        score={score({ concerns: TWO })}
        methods={[]}
        onChanged={() => {}}
      />
    )
    expect(
      within(screen.getByRole('group', { name: "The worker's concerns" })).getAllByRole('listitem')
    ).toHaveLength(2)
  })
})

describe('the concerns about the copied model', () => {
  const NAME = 'Concerns about the model it was copied from'
  const lines = (extra: Partial<ProductScore>): string[] => {
    render(
      <ProductReview portfolioId="f" productId="p" score={score(extra)} methods={[]} onChanged={() => {}} />
    )
    const group = screen.queryByRole('group', { name: NAME })
    const said = group
      ? within(group)
          .getAllByRole('listitem')
          .map((l) => l.textContent!)
      : []
    cleanup()
    return said
  }

  it('list what the worker said to each, those that hold too, and leave no heading without any', () => {
    const copied_concerns = [
      { concern: 'Wax is a proxy.', result: 'holds' as const, reason: '' },
      { concern: 'Glass is a guess.', result: 'settled' as const, reason: 'Its mass is delivered.' },
      { concern: 'Two sizes are stated.', result: 'unanswered' as const, reason: '' }
    ]
    expect(lines({ concerns: TWO, copied_concerns })).toEqual([
      'Wax is a proxy. Holds here too.',
      'Glass is a guess. Settled here: Its mass is delivered.',
      'Two sizes are stated. The worker did not say whether it holds here.'
    ])
    expect(lines({ concerns: TWO })).toEqual([])
  })

  it('stand in an opened review item too', () => {
    render(
      <ReviewItem
        item={item({
          concerns: [],
          copied_concerns: [{ concern: 'Glass is a guess.', result: 'settled', reason: 'Weighed.' }]
        })}
        onOpen={() => {}}
      />
    )
    fireEvent.click(screen.getByRole('button', { name: 'Why Candle has its priority' }))
    expect(screen.getByRole('group', { name: NAME }).textContent).toContain('Settled here: Weighed.')
  })
})

describe('a pilot waiting for its release', () => {
  const pilot = (concerns: string[]): void => {
    render(
      <PilotRow
        pilot={
          {
            task_id: 't',
            product: 'Candle',
            state: 'finished',
            self_score: 62,
            cost_usd: 1
          } as unknown as Family['pilots'][number]
        }
        score={score({ concerns })}
        choice={{ action: 'release' } as never}
        onChoose={() => {}}
        onOpen={() => {}}
      />
    )
  }

  it('carries the mark with its worker’s concerns, and none without', () => {
    pilot(TWO)
    fireEvent.focus(screen.getByRole('button', { name: /concern/i }))
    expect(screen.getByText(TWO[0])).toBeTruthy()
    cleanup()
    pilot([])
    expect(screen.queryByRole('button', { name: /concern/i })).toBeNull()
  })

  it('carries it for a pilot put aside, which has no score', () => {
    render(
      <PilotRow
        pilot={
          {
            task_id: 't',
            product: 'Candle',
            state: 'finished',
            result: 'deferred',
            concerns: TWO,
            cost_usd: 1
          } as unknown as Family['pilots'][number]
        }
        score={undefined}
        choice={{ action: 'release' } as never}
        onChoose={() => {}}
        onOpen={() => {}}
      />
    )
    expect(screen.getByRole('button', { name: /concern/i })).toBeTruthy()
  })
})
