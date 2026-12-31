// @vitest-environment jsdom
/** The list of what a work order changed in the shared knowledge: how far each correction reaches, and the way to it. */
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'

import OrderKnowledge from './OrderKnowledge'

afterEach(cleanup)

const change = { id: 'K-0001', version: 2, corrected: true, topic: 'Bottle material', current: true }

it('names each entry with the models outside the order, and opens it', () => {
  const onOpen = vi.fn()
  render(
    <OrderKnowledge
      onOpen={onOpen}
      changes={[
        { ...change, reason: 'The order says PET.', outside: 5 },
        { ...change, id: 'K-0002', version: 1, corrected: false, reason: null, outside: 0, current: false }
      ]}
    />
  )
  const [corrected, written] = screen.getAllByRole('listitem').map((li) => li.textContent)
  expect(corrected).toContain('K-0001 corrected to v2: Bottle material')
  expect(corrected).toContain('5 models outside this work order were built on the earlier version')
  expect(corrected).toContain('The order says PET.')
  expect(written).toBe('K-0002 new: Bottle material · changed again since')
  fireEvent.click(screen.getByRole('button', { name: 'Open knowledge entry K-0002' }))
  expect(onOpen).toHaveBeenCalledWith('K-0002')
})

it('shows nothing for an order that changed no entry', () => {
  const { container } = render(<OrderKnowledge changes={[]} onOpen={() => {}} />)
  expect(container.textContent).toBe('')
})
