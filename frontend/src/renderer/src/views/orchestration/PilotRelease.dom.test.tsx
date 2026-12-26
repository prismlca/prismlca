import { screen, within } from '@testing-library/react'
import { expect, it } from 'vitest'

import { renderWithPrism } from '../../test/render'
import PilotRelease from './PilotRelease'

const SCORES = 'GET /api/v1/orchestration/portfolios/pf/scores'

/** One family whose pilot was sent back once: with its worker (`open`), or returned. */
const view = (open: boolean): never =>
  ({
    summary: {
      families: [
        {
          family: 'Shampoo',
          released: false,
          standing: open ? 'open' : 'held',
          followers: 3,
          knowledge: [],
          pilots: [
            {
              task_id: 't1',
              product_id: 'p1',
              product: 'Shampoo Repair',
              state: open ? 'running' : 'finished',
              cost_usd: 1,
              blocking: [],
              revise: { refused: null, outdated: false, open, revisions: [{ at: 'x', note: 'PET.' }] }
            }
          ]
        }
      ]
    },
    forecast: { families: [], expectedUsd: null, worstUsd: 1, leftUsd: 5, basis: '' }
  }) as never

const card = (open: boolean): JSX.Element => (
  <PilotRelease
    portfolioId="pf"
    view={view(open)}
    automatic
    goesOn={false}
    busy={false}
    blocked={false}
    onRelease={() => {}}
    onOpen={() => {}}
  />
)

it('reads the review light anew when a revised pilot returns', async () => {
  const { prism, rerender } = renderWithPrism(card(true), {
    routes: { [SCORES]: { scores: { p1: { priority: 10, light: 'green' } }, methods: [] } }
  })
  const row = await screen.findByRole('rowgroup', { name: 'Family Shampoo' })
  await within(row).findByLabelText('Green, priority 10')
  prism.setRoute(SCORES, { scores: { p1: { priority: 90, light: 'red' } }, methods: [] })
  rerender(card(false))
  expect(await within(row).findAllByLabelText('Red, priority 90')).toBeTruthy()
})
