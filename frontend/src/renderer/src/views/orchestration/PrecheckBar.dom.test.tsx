import { describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import type { ConfirmSpec } from '../ConfirmDialog'
import PrecheckBar from './PrecheckBar'
import { LeftOut, RecheckEntries } from './RecheckEntries'
import { workOrderApi, type WorkOrder, type WorkTarget } from './workOrderApi'

/**
 * The pre-check's button spends nothing on its first click: it says how many models, which model and about what it
 * costs, and only the confirmation sends requests. What it came to is said as advice,
 * and leaves a model out only on a further click.
 */
const order = (precheck: WorkOrder['precheck'], patch: Partial<WorkOrder> = {}): WorkOrder =>
  ({
    id: 'wo1',
    origin: 'knowledge',
    state: 'draft',
    dry_run: { at: '2026-12-05T18:00:00Z' },
    dry_run_current: true,
    precheck,
    ...patch
  }) as WorkOrder

function mount(o: WorkOrder, estimate: Record<string, unknown> = {}) {
  let finish: (r: unknown) => void = () => {}
  const precheck = vi.fn(() => new Promise((done) => (finish = done)))
  const orchestration = {
    estimatePrecheck: vi.fn(async () => ({
      targets: 39,
      modelLabel: 'Claude Sonnet',
      usd: { low: 0.4, high: 1.2 },
      ...estimate
    })),
    precheck,
    stopPrecheck: vi.fn(),
    onPrecheckProgress: () => () => {}
  }
  ;(window as unknown as { prism: unknown }).prism = { orchestration }
  const on = {
    confirm: vi.fn<(s: ConfirmSpec) => void>(),
    order: vi.fn(),
    reload: vi.fn(),
    update: vi.fn(),
    error: vi.fn()
  }
  render(
    <PrecheckBar
      order={o}
      disabled={false}
      provider="Anthropic"
      onConfirm={on.confirm}
      onOrder={on.order}
      onReload={on.reload}
      onUpdate={on.update}
      onError={on.error}
    />
  )
  return { ...on, orchestration, finish: (r: unknown) => finish(r) }
}

const NONE = { nothing: 0, work: 0, open: 39, left_out: 0, can_leave_out: 0, spent_usd: 0 }

describe('the pre-check of a knowledge re-check', () => {
  it('says what it costs on the first click and asks on the second, then reads the order again', async () => {
    const m = mount(order(NONE))
    fireEvent.click(screen.getByRole('button', { name: 'Pre-check with AI…' }))
    await waitFor(() => expect(m.confirm).toHaveBeenCalled())
    const spec = m.confirm.mock.calls[0][0]
    expect(spec.title).toBe('Pre-check 39 models with AI?')
    expect(spec.message).toContain('Claude Sonnet')
    expect(spec.message).toContain('about $0.40–$1.2; Anthropic bills you for it')
    expect(m.orchestration.precheck).not.toHaveBeenCalled()

    spec.onConfirm()
    fireEvent.click(await screen.findByRole('button', { name: 'Stop the pre-check' }))
    expect(m.orchestration.stopPrecheck).toHaveBeenCalled()
    m.finish({ error: 'Stopped by you.' })
    expect(await screen.findByText('Stopped by you.')).toBeTruthy()
    expect(m.reload).toHaveBeenCalledTimes(1)
  })

  it('says why it cannot, and asks nothing', async () => {
    const m = mount(order(NONE), { error: 'The mode is off.' })
    fireEvent.click(screen.getByRole('button', { name: 'Pre-check with AI…' }))
    await waitFor(() => expect(m.error).toHaveBeenCalledWith('The mode is off.'))
    expect(m.confirm).not.toHaveBeenCalled()
  })

  it('counts what it came to as advice, and offers only what is left', () => {
    mount(order({ nothing: 14, work: 20, open: 5, left_out: 0, can_leave_out: 14, spent_usd: 0.61 }))
    const group = screen.getByRole('group', { name: 'Pre-check' })
    expect(group.textContent).toContain('nothing to change in 14 models, something to do or unclear in 20')
    expect(group.textContent).toContain('$0.61 spent')
    expect(group.textContent).toContain('Start still hands every target to the AI worker')
    expect(screen.getByRole('button', { name: 'Pre-check the other 5 with AI…' })).toBeTruthy()
  })

  it('leaves the models with nothing to change out on a click, says what that means, and takes it back', async () => {
    const after = order({ ...NONE, nothing: 14, open: 0, left_out: 14 })
    const leaveOut = vi.spyOn(workOrderApi, 'leaveOut').mockResolvedValue(after)
    const m = mount(order({ ...NONE, nothing: 14, open: 0, can_leave_out: 14 }))
    fireEvent.click(screen.getByRole('button', { name: 'Leave 14 models out' }))
    await waitFor(() => expect(m.order).toHaveBeenCalledWith(after))
    expect(leaveOut).toHaveBeenLastCalledWith('wo1', true)
    cleanup()

    mount(after)
    expect(screen.getByRole('group', { name: 'Pre-check' }).textContent).toContain('14 models left out')
    expect(screen.queryByRole('button', { name: /^Leave/ })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Check all again' }))
    await waitFor(() => expect(leaveOut).toHaveBeenLastCalledWith('wo1', false))
  })

  it('offers the rest once some are left out', () => {
    mount(order({ ...NONE, nothing: 14, open: 0, left_out: 13, can_leave_out: 1 }))
    expect(screen.getByRole('button', { name: 'Leave 1 more model out' })).toBeTruthy()
  })

  it('offers to update the affected models in one step once every model is checked', () => {
    const m = mount(order({ ...NONE, nothing: 177, work: 72, open: 0, can_leave_out: 175 }))
    // Two with nothing to change cannot be left out (newer product data waits): they go along.
    fireEvent.click(screen.getByRole('button', { name: 'Update the 74 affected models…' }))
    expect(m.update).toHaveBeenCalledTimes(1)
    for (const p of [
      { nothing: 10, work: 3, open: 2, can_leave_out: 10 },
      { nothing: 14, work: 0, open: 0, can_leave_out: 14 }
    ]) {
      cleanup()
      mount(order({ ...NONE, ...p }))
      expect(screen.queryByRole('button', { name: /^Update the/ })).toBeNull()
    }
  })

  it('gives one model left out to the worker after all, only before the start', async () => {
    const leaveOut = vi.spyOn(workOrderApi, 'leaveOut').mockResolvedValue(order(NONE))
    const target = { product_id: 'p1', product_name: 'Mild' } as WorkTarget
    const on = { onOrder: vi.fn(), onError: vi.fn() }
    render(<LeftOut order={order(NONE)} target={target} {...on} />)
    fireEvent.click(screen.getByRole('button', { name: 'Check Mild after all' }))
    await waitFor(() => expect(on.onOrder).toHaveBeenCalled())
    expect(leaveOut).toHaveBeenLastCalledWith('wo1', false, 'p1')
    cleanup()
    render(<LeftOut order={order(NONE, { state: 'started' })} target={target} {...on} />)
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('shows nothing for another work order, and no button once the check has started', () => {
    mount(order(null))
    expect(screen.queryByRole('group')).toBeNull()
    mount(
      order(
        { nothing: 1, work: 0, open: 1, left_out: 0, can_leave_out: 0, spent_usd: 0 },
        { state: 'started' }
      )
    )
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('says its verdict beside the entry it is about, at its version', () => {
    render(
      <RecheckEntries
        entries={[
          { id: 'K-0001', version: 2, topic: 'Cap' },
          { id: 'K-0002', version: 1, topic: 'Pump' }
        ]}
        precheck={[
          { id: 'K-0001', version: 2, result: 'not_applicable', reason: 'A tube.', model: 'm' },
          { id: 'K-0002', version: 9, result: 'satisfied', reason: null, model: 'm' }
        ]}
      />
    )
    const [cap, pump] = screen.getAllByRole('listitem')
    expect(cap.textContent).toContain('Pre-check: does not apply — A tube.')
    expect(pump.textContent).not.toContain('Pre-check')
  })
})
