import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'

import type { RunLive } from '../../../../shared/orchestration'
import { renderWithPrism } from '../../test/render'
import RunsTab from './RunsTab'

/**
 * The run board: a working run with what it has spent, holds back and can overrun, its products in hand
 * (a click opens the model's chat, Take over asks first), Pause, Stop now and Cancel remaining (asked
 * first); a paused run says why it waits and offers Resume; Batch health shows what the records say.
 */
const B = '/api/v1/orchestration'

const task = (id: string, name: string, state: string, extra: Record<string, unknown> = {}) => ({
  id,
  product_id: `p-${id}`,
  product_name: name,
  state,
  result: null,
  attempts: 1,
  chat_id: `chat-${id}`,
  database: name,
  binding_state: 'incomplete',
  cost_usd: 0.4,
  note: null,
  ...extra
})

const run = (state: string, extra: Record<string, unknown> = {}) => ({
  id: 'r1',
  title: 'Build Drugstore',
  state,
  spent_usd: 1.25,
  note: null,
  pause_rule: null,
  created_at: '2026-12-05T18:00:00Z',
  updated_at: '2026-12-05T18:00:00Z',
  limits: { workers: 4, budget_usd: 20, cap_usd: 4 },
  tasks: [task('t1', 'Shampoo Repair', 'running'), task('t2', 'Liquid soap', 'queued', { chat_id: null })],
  ...extra
})

const live: RunLive = {
  runId: 'r1',
  title: 'Build Drugstore',
  phase: 'working',
  why: null,
  workers: { started: 4, now: 3 },
  provider: 'anthropic',
  providerPauseMs: 0,
  budget: { usd: 20, spent: 1.25, heldBack: 3.9, surcharge: 0.5 },
  products: [
    {
      taskId: 't1',
      product: 'Shampoo Repair',
      chatId: 'chat-t1',
      database: 'Shampoo Repair',
      step: 'working',
      since: Date.now() - 65_000,
      costUsd: 0.4
    }
  ],
  waitingForBudget: ['Liquid soap']
}

const health = {
  counts: { running: 1, queued: 1 },
  gate_failures: [{ gate: 'health', message: 'An exchange has no amount.', times: 3 }],
  decisions: [{ question: 'Which fill volume?', products: 2 }],
  legs: [{ leg: 'research', requests: 4, cost_usd: 0.6, dearest_usd: 0.2 }],
  pause: null
}

function mount(opts: { state: string; active: string | null; extra?: Record<string, unknown> }) {
  const calls = {
    pauseRun: vi.fn(async () => ({})),
    stopRun: vi.fn(async () => ({})),
    cancelRun: vi.fn(async () => ({})),
    resumeRun: vi.fn(async () => ({ runId: 'r1' })),
    takeOverTask: vi.fn(async () => ({}))
  }
  const onGoToChat = vi.fn()
  renderWithPrism(<RunsTab portfolioId="pf" onGoToChat={onGoToChat} />, {
    routes: {
      [`GET ${B}/portfolios/pf/runs`]: { runs: [{ ...run(opts.state, opts.extra), tasks: 2, finished: 0 }] },
      [`GET ${B}/runs/r1/health`]: health,
      [`GET ${B}/runs/r1`]: run(opts.state, opts.extra)
    },
    overrides: {
      orchestration: {
        activeRun: async () => opts.active,
        liveRun: async () => (opts.active ? live : null),
        ...calls
      }
    }
  })
  return { calls, onGoToChat }
}

describe('the run board', () => {
  it('shows a working run with its money, its products in hand and its operations', async () => {
    const { calls, onGoToChat } = mount({ state: 'running', active: 'r1' })
    const board = await screen.findByRole('region', { name: 'Run board' })
    await within(board).findByText('Being built now')
    expect(within(board).getByLabelText('Run cost').textContent).toBe(
      '$1.25 of $20.00 · $3.90 held back · at most $1.50 over'
    )
    expect(within(board).getByText(/3 of 4 at a time \(the provider was overloaded\)/)).toBeTruthy()

    const workers = within(board).getByRole('region', { name: 'Products being built' })
    expect(within(workers).getByText('Building')).toBeTruthy()
    expect(within(workers).getByText('1 min 5 s')).toBeTruthy()
    expect(within(workers).getByText(/^Waiting for budget: Liquid soap\./)).toBeTruthy()
    fireEvent.click(within(workers).getByRole('button', { name: 'Open the chat of Shampoo Repair' }))
    expect(onGoToChat).toHaveBeenCalledWith('Shampoo Repair', 'chat-t1')

    fireEvent.click(within(workers).getByRole('button', { name: 'Take over Shampoo Repair' }))
    const ask = await screen.findByRole('dialog')
    expect(within(ask).getByText(/The other products go on/)).toBeTruthy()
    fireEvent.click(within(ask).getByRole('button', { name: 'Take over' }))
    await waitFor(() => expect(calls.takeOverTask).toHaveBeenCalledWith('r1', 't1'))

    fireEvent.click(within(board).getByRole('button', { name: 'Pause batch run' }))
    await waitFor(() => expect(calls.pauseRun).toHaveBeenCalledWith('r1'))
    fireEvent.click(within(board).getByRole('button', { name: 'Stop batch run now' }))
    await waitFor(() => expect(calls.stopRun).toHaveBeenCalledWith('r1'))
    fireEvent.click(within(board).getByRole('button', { name: 'Cancel the rest of the batch run' }))
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel remaining' })
    )
    await waitFor(() => expect(calls.cancelRun).toHaveBeenCalledWith('r1'))
  })

  it('says why a paused run waits and offers Resume', async () => {
    const { calls } = mount({
      state: 'interrupted',
      active: null,
      extra: { pause_rule: 'budget', note: 'The run’s budget of $20.00 cannot hold another product.' }
    })
    const board = await screen.findByRole('region', { name: 'Run board' })
    await within(board).findByText(/^Budget: The run’s budget of \$20\.00 cannot hold another product\.$/)
    expect(within(board).queryByRole('region', { name: 'Products being built' })).toBeNull()
    fireEvent.click(within(board).getByRole('button', { name: 'Resume batch run' }))
    await waitFor(() => expect(calls.resumeRun).toHaveBeenCalledWith('r1'))
  })

  it('says a pause of yours once', async () => {
    mount({ state: 'interrupted', active: null, extra: { pause_rule: 'user', note: 'Paused by you.' } })
    const board = await screen.findByRole('region', { name: 'Run board' })
    expect((await within(board).findByText(/Paused by you/)).textContent).toBe('Paused by you.')
  })

  it('shows what the records say across products, and every product of the run', async () => {
    mount({ state: 'interrupted', active: null })
    const health = await screen.findByRole('region', { name: 'Batch health' })
    expect(within(health).getByText('An exchange has no amount.')).toBeTruthy()
    expect(within(health).getByText(/Which fill volume\?/).textContent).toBe('2 products: Which fill volume?')
    expect(within(health).getByRole('table', { name: 'Cost per part of a turn' }).textContent).toContain(
      'Research'
    )
    const table = screen.getByRole('table', { name: 'Products of the batch run' })
    expect(within(table).getByRole('button', { name: 'Open the chat of Shampoo Repair' })).toBeTruthy()
    expect(within(table).getByRole('button', { name: 'Take over Liquid soap' })).toBeTruthy()
  })

  it('says how to start when the portfolio has no run', async () => {
    renderWithPrism(<RunsTab portfolioId="pf" onGoToChat={() => {}} />, {
      routes: { [`GET ${B}/portfolios/pf/runs`]: { runs: [] } }
    })
    expect(await screen.findByText(/No batch run yet/)).toBeTruthy()
  })
})
