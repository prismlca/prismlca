import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'

import { renderWithPrism } from '../../test/render'
import RunStrip from './RunStrip'

/**
 * The batch run strip: it shows the working run before an older one, pauses it, offers Resume for a paused
 * run with the reason it waits, and opens the run board for the rest. Nothing appears for a portfolio
 * without runs.
 */
const B = '/api/v1/orchestration'

const summary = (id: string, state: string) => ({
  id,
  title: `Run ${id}`,
  state,
  spent_usd: 1.5,
  tasks: 2,
  finished: 1,
  created_at: '2026-12-05T18:00:00Z',
  updated_at: '2026-12-05T18:00:00Z'
})

const detail = (id: string, state: string) => ({
  ...summary(id, state),
  note: state === 'interrupted' ? 'Stopped by you.' : null,
  tasks: [
    {
      id: 't1',
      product_id: 'p1',
      product_name: 'Shampoo Repair',
      state: 'finished',
      result: 'done',
      attempts: 1,
      database: 'Shampoo Repair',
      binding_state: 'needs_review',
      cost_usd: 1.2,
      note: null
    },
    {
      id: 't2',
      product_id: 'p2',
      product_name: 'Liquid soap',
      state: 'needs_attention',
      result: null,
      attempts: 3,
      database: 'Liquid soap',
      binding_state: 'incomplete',
      cost_usd: 0.3,
      note: 'Three attempts ended without finish.'
    }
  ]
})

function mount(opts: { active: string | null; runs: string[][] }) {
  const pauseRun = vi.fn(async () => ({}))
  const resumeRun = vi.fn(async () => ({ runId: 'r1' }))
  const onOpenBoard = vi.fn()
  const routes: Record<string, unknown> = {
    [`GET ${B}/portfolios/pf/runs`]: { runs: opts.runs.map(([id, s]) => summary(id, s)) }
  }
  for (const [id, s] of opts.runs) {
    const { tasks, ...rest } = detail(id, s)
    const counts: Record<string, number> = {}
    for (const t of tasks) counts[t.state] = (counts[t.state] ?? 0) + 1
    routes[`GET ${B}/runs/${id}`] = { ...rest, counts, total: tasks.length }
  }
  const view = renderWithPrism(
    <RunStrip portfolioId="pf" rev={0} onChanged={() => {}} onOpenBoard={onOpenBoard} />,
    {
      routes,
      overrides: { orchestration: { activeRun: async () => opts.active, pauseRun, resumeRun } }
    }
  )
  return { ...view, pauseRun, resumeRun, onOpenBoard }
}

describe('the batch run strip', () => {
  it('shows the working run first, and Pause pauses it', async () => {
    const { pauseRun, onOpenBoard } = mount({
      active: 'r2',
      runs: [
        ['r1', 'interrupted'],
        ['r2', 'running']
      ]
    })
    const strip = await screen.findByRole('region', { name: 'Batch run' })
    await within(strip).findByText('Run r2')
    expect(within(strip).getByText('Working')).toBeTruthy()
    expect(within(strip).getByText(/1 of 2 finished · 1 need you · \$1\.50 spent/)).toBeTruthy()
    fireEvent.click(within(strip).getByRole('button', { name: 'Pause batch run' }))
    await waitFor(() => expect(pauseRun).toHaveBeenCalledWith('r2'))
    fireEvent.click(within(strip).getByRole('button', { name: 'Open run board' }))
    expect(onOpenBoard).toHaveBeenCalled()
  })

  it('offers Resume for a paused run and says why it waits', async () => {
    const { resumeRun } = mount({ active: null, runs: [['r1', 'interrupted']] })
    const strip = await screen.findByRole('region', { name: 'Batch run' })
    await within(strip).findByText('Paused')
    expect(within(strip).getByText('Stopped by you.')).toBeTruthy()
    fireEvent.click(within(strip).getByRole('button', { name: 'Resume batch run' }))
    await waitFor(() => expect(resumeRun).toHaveBeenCalledWith('r1'))
  })

  it('shows a paused run before a newer one that is done', async () => {
    mount({
      active: null,
      runs: [
        ['r3', 'done'],
        ['r1', 'interrupted']
      ]
    })
    const strip = await screen.findByRole('region', { name: 'Batch run' })
    await within(strip).findByText('Run r1')
    expect(within(strip).getByRole('button', { name: 'Resume batch run' })).toBeTruthy()
  })

  it('shows nothing for a portfolio without runs', async () => {
    const { prism } = mount({ active: null, runs: [] })
    await waitFor(() => expect(prism.calls.some((c) => c.path.endsWith('/runs'))).toBe(true))
    expect(screen.queryByRole('region', { name: 'Batch run' })).toBeNull()
  })
})
