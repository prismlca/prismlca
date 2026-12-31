// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, it, vi } from 'vitest'

import ResultsOverview from './ResultsOverview'
import { reviewApi, type ResultsChartData } from './reviewApi'

vi.mock('./SpreadChart', () => ({ default: () => <div role="img" aria-label="chart" /> }))
afterEach(cleanup)

const answer = (method: string): ResultsChartData =>
  ({
    methods: [['Climate'], ['Water']],
    method_keys: ['climate', 'water'],
    method,
    unit: 'kg',
    products: 1,
    states: { accepted: 1 },
    lights: {},
    points:
      method === 'climate'
        ? [{ product_id: '1', name: 'Soap', family: 'Soap', state: 'accepted', score: 1, per_quantity: null }]
        : [],
    other_unit: 0,
    ranges: []
  }) as unknown as ResultsChartData

it('an indicator without a result leaves the way back to the others', async () => {
  vi.spyOn(reviewApi, 'resultsChart').mockImplementation(async (_, m) => answer(m ?? 'climate'))
  render(<ResultsOverview portfolioId="p" rev={0} onGoToChat={() => {}} />)
  await screen.findByRole('img', { name: 'chart' })
  const pick = screen.getByRole('combobox', { name: 'Indicator of the chart' })
  fireEvent.change(pick, { target: { value: 'water' } })
  await screen.findByText('No product has a result for this indicator.')
  fireEvent.change(screen.getByRole('combobox', { name: 'Indicator of the chart' }), {
    target: { value: 'climate' }
  })
  await screen.findByRole('img', { name: 'chart' })
})
