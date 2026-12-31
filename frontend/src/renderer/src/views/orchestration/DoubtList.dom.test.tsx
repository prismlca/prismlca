import { fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { describe, expect, it, vi } from 'vitest'

import { renderWithPrism } from '../../test/render'
import DecisionGroup from './DecisionGroup'
import DoubtList from './DoubtList'
import DoubtNotes from './DoubtNotes'
import type { ListedDoubt } from './doubtsApi'
import type { DecisionGroup as Group } from './reviewApi'

vi.mock('../../lib/download', () => ({ deliverBase64: vi.fn() }))
import { deliverBase64 } from '../../lib/download'

/**
 * Delivered values in doubt: an answer goes only with a judgement of each, the list judges one at once and hands
 * the values to correct over as a file, and a model says what its data are doubted for.
 */
const DOUBTS = '/api/v1/orchestration/portfolios/pf/doubts'

const doubt: ListedDoubt = {
  id: 'V-1',
  product_id: 'p1',
  key: 'S-1',
  name: 'Shampoo Mild',
  family: 'Shampoo',
  field: 'volume',
  field_words: 'volume',
  delivered: '1 l',
  likely: '750 ml',
  reason: 'The gross weight is 0.81 kg.',
  state: 'suspected',
  right_value: '',
  column: 'Volume',
  cell: '1 l'
}

const group: Group = {
  group_id: 'D-1',
  question: 'Is the content 1 l or 750 ml?',
  family: 'Shampoo',
  affects: [],
  consequences: [],
  options: ['1 l', '750 ml'],
  info_needed: [],
  products: [{ id: 'p1', key: 'S-1', name: 'Shampoo Mild' }],
  product_count: 1,
  needs: ['D-1'],
  runs: 1,
  doubts: [doubt]
}

describe('a decision over a delivered value in doubt', () => {
  it('is answered only with a judgement of the value, which goes along', () => {
    const onAnswer = vi.fn()
    render(<DecisionGroup group={group} busy={false} onAnswer={onAnswer} />)
    fireEvent.click(screen.getByRole('button', { name: '750 ml' }))
    const send = screen.getByRole('button', { name: 'Answer D-1' }) as HTMLButtonElement
    expect(send.disabled).toBe(true)
    fireEvent.click(screen.getByRole('button', { name: 'Wrong: the volume of Shampoo Mild' }))
    const right = screen.getByLabelText('Right value for the volume of Shampoo Mild') as HTMLInputElement
    expect(right.value).toBe('750 ml')
    fireEvent.change(right, { target: { value: '0.7 l' } })
    fireEvent.blur(right)
    fireEvent.click(send)
    expect(onAnswer).toHaveBeenCalledWith('D-1', '750 ml', false, [
      { id: 'V-1', verdict: 'wrong', right_value: '0.7 l' }
    ])
  })
})

describe('the list of delivered values in doubt', () => {
  it('judges one, and exports those to correct', async () => {
    const judge = vi.fn((_body: unknown, _path: string) => ({ judged: true }))
    renderWithPrism(
      <DoubtList portfolioId="pf" stamp={1} busy={false} run={(fn) => void fn()} onError={() => {}} />,
      {
        routes: {
          [`GET ${DOUBTS}`]: { doubts: [doubt] },
          [`PUT ${DOUBTS}/V-1`]: judge,
          [`GET ${DOUBTS}/export`]: { filename: 'x.xlsx', base64: 'eA==', mime: 'x', rows: 1 }
        }
      }
    )
    const list = await screen.findByRole('region', { name: 'Delivered values in doubt' })
    expect(list.textContent).toContain('volume delivered as 1 l, likely 750 ml')
    fireEvent.click(within(list).getByRole('button', { name: 'Not sure: the volume of Shampoo Mild' }))
    expect(judge).not.toHaveBeenCalled()
    fireEvent.click(within(list).getByRole('button', { name: 'Wrong: the volume of Shampoo Mild' }))
    await waitFor(() =>
      expect(judge).toHaveBeenCalledWith({ verdict: 'wrong', right_value: '750 ml' }, expect.any(String))
    )
    fireEvent.click(within(list).getByRole('button', { name: 'Export the values to correct as XLSX' }))
    await waitFor(() => expect(deliverBase64).toHaveBeenCalledWith('eA==', 'x.xlsx', 'x'))
  })
})

describe('a doubt an open decision asks about', () => {
  it('is judged there, not a second time in the list', async () => {
    renderWithPrism(
      <DoubtList
        portfolioId="pf"
        stamp={1}
        busy={false}
        asked={{ 'V-1': 'D-1' }}
        run={() => {}}
        onError={() => {}}
      />,
      { routes: { [`GET ${DOUBTS}`]: { doubts: [doubt] } } }
    )
    const list = await screen.findByRole('region', { name: 'Delivered values in doubt' })
    expect(list.textContent).toContain('Judged with the answer to D-1')
    expect(within(list).queryByRole('button', { name: /^Wrong/ })).toBeNull()
  })
})

describe('a correction given elsewhere', () => {
  it('stands in the field when the list is read again, and is not overwritten on leaving it', async () => {
    let now = doubt
    const judge = vi.fn((_body: unknown, _path: string) => ({ judged: true }))
    const list = (stamp: number): JSX.Element => (
      <DoubtList portfolioId="pf" stamp={stamp} busy={false} run={(fn) => void fn()} onError={() => {}} />
    )
    const { rerender } = renderWithPrism(list(1), {
      routes: { [`GET ${DOUBTS}`]: () => ({ doubts: [now] }), [`PUT ${DOUBTS}/V-1`]: judge }
    })
    await screen.findByRole('region', { name: 'Delivered values in doubt' })
    now = { ...doubt, state: 'wrong', right_value: '700 ml' }
    rerender(list(2))
    const right = (await screen.findByLabelText(
      'Right value for the volume of Shampoo Mild'
    )) as HTMLInputElement
    expect(right.value).toBe('700 ml')
    fireEvent.blur(right)
    expect(judge).not.toHaveBeenCalled()
  })
})

describe('what a model says of its data', () => {
  it('names the judgement, and that it came after the model was built', () => {
    const why = 'Its result is not put per quantity: the delivered volume, 1 l, is confirmed wrong.'
    const { container } = render(
      <DoubtNotes
        doubts={[{ ...doubt, state: 'wrong', right_value: '700 ml', after_build: true }]}
        why={why}
      />
    )
    expect(container.textContent).toContain('Delivered volume, 1 l: confirmed wrong, right is 700 ml.')
    expect(container.textContent).toContain('build it again')
    expect(container.textContent).toContain(why)
  })
})
