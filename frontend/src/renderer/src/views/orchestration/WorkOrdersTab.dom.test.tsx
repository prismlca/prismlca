import { describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, screen, waitFor, within } from '@testing-library/react'

import { renderWithPrism } from '../../test/render'
import type { ConfirmSpec } from '../ConfirmDialog'
import { workOrderApi, type WorkOrder } from './workOrderApi'
import WorkOrdersTab from './WorkOrdersTab'

/**
 * Starting a work order says first what it hands to an AI worker and what that may cost, as Build models does; an
 * order whose targets all follow the plan spends nothing and starts at once. The buttons that ask a model for a
 * filter or a plan name the model and about what a proposal costs.
 */
const B = '/api/v1/orchestration'

const ORDER = {
  id: 'wo1',
  portfolio_id: 'pf',
  title: 'Recycled PET',
  origin: 'user',
  state: 'draft',
  selection: 'family = "Shampoo"',
  intent: 'Use recycled PET.',
  plan: null,
  ambiguous: 'agent',
  dry_run: { at: '2026-12-05T18:00:00Z' },
  dry_run_current: true,
  run_id: null,
  runs: [],
  targets: [],
  targets_total: 3,
  answered_waiting: 0,
  counts: { verdict: { ambiguous: 3 }, outcome: {} }
}

const PREVIEW = {
  products: 2,
  workers: 2,
  budgetUsd: 50,
  capUsd: 4,
  capSource: 'profile',
  surchargeUsd: 0.4,
  overrunUsd: 0.8,
  dearestUsd: 0,
  requests: 0,
  planned: 1,
  ending: 0,
  modelLabel: 'Claude Sonnet'
}

function mount(preview: Record<string, unknown>, order: unknown = ORDER) {
  const onConfirm = vi.fn<(spec: ConfirmSpec) => void>()
  const startWorkOrder = vi.fn(async () => ({ runId: 'r1' }))
  const previewWorkOrder = vi.fn(async () => preview)
  const estimateProposals = vi.fn(async () => ({
    model: 'anthropic/claude-sonnet',
    modelLabel: 'Claude Sonnet',
    filterUsd: { low: 0.004, high: 0.07 },
    planUsd: { low: 0.012, high: 0.08 }
  }))
  renderWithPrism(
    <WorkOrdersTab portfolioId="pf" onOpenRuns={() => {}} onOpenEntry={() => {}} onConfirm={onConfirm} />,
    {
      routes: {
        [`GET ${B}/portfolios/pf/work-orders`]: [
          {
            id: 'wo1',
            title: 'Recycled PET',
            origin: 'user',
            state: 'draft',
            run_id: null,
            run_state: null,
            targets: 3
          }
        ],
        [`GET ${B}/work-orders/wo1`]: order,
        [`GET ${B}/work-orders/wo1/targets`]: { targets: [], total: 0, offset: 0, limit: 100 },
        [`GET ${B}/portfolios/pf/selection`]: {
          counts: { match: 3, no: 0, unknown: 0 },
          matches: [],
          unknown: []
        }
      },
      overrides: { orchestration: { previewWorkOrder, startWorkOrder, estimateProposals } }
    }
  )
  return { onConfirm, startWorkOrder, previewWorkOrder, estimateProposals }
}

async function openOrder(): Promise<HTMLElement> {
  fireEvent.click(await screen.findByRole('button', { name: 'Open the work order Recycled PET' }))
  return screen.findByRole('region', { name: 'Dry run' })
}

describe('starting a work order', () => {
  it('says what goes to an AI worker and what it may cost before it starts', async () => {
    const view = mount(PREVIEW)
    const dry = await openOrder()
    fireEvent.click(within(dry).getByRole('button', { name: 'Start' }))
    await waitFor(() => expect(view.onConfirm).toHaveBeenCalled())
    expect(view.previewWorkOrder).toHaveBeenCalledWith('wo1', false)
    const spec = view.onConfirm.mock.calls[0][0]
    expect(spec.title).toBe('Start “Recycled PET”?')
    expect(spec.message).toContain('2 targets go to an AI worker (Claude Sonnet)')
    expect(spec.message).toContain('One target follows the plan step by step, at no cost.')
    expect(spec.message).toContain('The run’s budget is $50.00')
    expect(view.startWorkOrder).not.toHaveBeenCalled()
    spec.onConfirm()
    await waitFor(() => expect(view.startWorkOrder).toHaveBeenCalledWith('wo1', { ai: 2, queued: 3 }))
  })

  it('starts at once when no target goes to an AI worker', async () => {
    const view = mount({ ...PREVIEW, products: 0, planned: 3 })
    const dry = await openOrder()
    fireEvent.click(within(dry).getByRole('button', { name: 'Start' }))
    await waitFor(() => expect(view.startWorkOrder).toHaveBeenCalledWith('wo1', { ai: 0, queued: 3 }))
    expect(view.onConfirm).not.toHaveBeenCalled()
  })

  it('updates the affected models: leaves the others out, asks, and gives them back on Cancel', async () => {
    const precheck = { nothing: 1, work: 2, open: 0, left_out: 0, can_leave_out: 1, spent_usd: 0.1 }
    const checked = { ...ORDER, origin: 'knowledge', precheck } as unknown as WorkOrder
    const marked = { ...checked, precheck: { ...precheck, left_out: 1, can_leave_out: 0 } } as WorkOrder
    const leaveOut = vi
      .spyOn(workOrderApi, 'leaveOut')
      .mockImplementation(async (_id, out) => (out ? marked : checked))
    const view = mount(PREVIEW, checked)
    await openOrder()
    fireEvent.click(screen.getByRole('button', { name: 'Update the 2 affected models…' }))
    await waitFor(() => expect(view.onConfirm).toHaveBeenCalled())
    expect(leaveOut.mock.calls).toEqual([['wo1', true]])
    expect(view.startWorkOrder).not.toHaveBeenCalled()
    view.onConfirm.mock.calls[0][0].onCancel?.()
    await waitFor(() => expect(leaveOut).toHaveBeenLastCalledWith('wo1', false))

    fireEvent.click(await screen.findByRole('button', { name: 'Update the 2 affected models…' }))
    await waitFor(() => expect(view.onConfirm).toHaveBeenCalledTimes(2))
    view.onConfirm.mock.calls[1][0].onConfirm()
    await waitFor(() => expect(view.startWorkOrder).toHaveBeenCalledWith('wo1', { ai: 2, queued: 3 }))
    cleanup()

    // One the person took back ("Check … after all") is not left out again behind their back.
    leaveOut.mockClear()
    const chosen = { ...precheck, nothing: 3, left_out: 2, can_leave_out: 1 }
    const again = mount(PREVIEW, { ...checked, precheck: chosen })
    await openOrder()
    fireEvent.click(screen.getByRole('button', { name: 'Update the 3 affected models…' }))
    await waitFor(() => expect(again.onConfirm).toHaveBeenCalled())
    again.onConfirm.mock.calls[0][0].onCancel?.()
    expect(leaveOut).not.toHaveBeenCalled()
    leaveOut.mockRestore()
  })

  it('names the model and about what a proposal costs on its button', async () => {
    mount(PREVIEW)
    await openOrder()
    expect(
      await screen.findByRole('button', { name: 'Propose a filter · Claude Sonnet · about $0.01–$0.07' })
    ).toBeTruthy()
    expect(
      screen.getByRole('button', { name: 'Propose a plan · Claude Sonnet · about $0.01–$0.08' })
    ).toBeTruthy()
  })
})
