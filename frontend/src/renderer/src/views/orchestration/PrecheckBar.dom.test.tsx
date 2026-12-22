import { describe, expect, it, vi } from 'vitest'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'

import type { ConfirmSpec } from '../ConfirmDialog'
import PrecheckBar from './PrecheckBar'
import { RecheckEntries } from './RecheckEntries'
import type { WorkOrder } from './workOrderApi'

/**
 * The pre-check's button spends nothing on its first click: it says how many models, which model and about what it
 * costs, and only the confirmation sends requests. What it came to is said as advice.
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
  const on = { confirm: vi.fn<(s: ConfirmSpec) => void>(), reload: vi.fn(), error: vi.fn() }
  render(
    <PrecheckBar
      order={o}
      disabled={false}
      provider="Anthropic"
      onConfirm={on.confirm}
      onReload={on.reload}
      onError={on.error}
    />
  )
  return { ...on, orchestration, finish: (r: unknown) => finish(r) }
}

const NONE = { nothing: 0, work: 0, open: 39, spent_usd: 0 }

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
    mount(order({ nothing: 14, work: 20, open: 5, spent_usd: 0.61 }))
    const group = screen.getByRole('group', { name: 'Pre-check' })
    expect(group.textContent).toContain('nothing to change in 14 models, something to do or unclear in 20')
    expect(group.textContent).toContain('$0.61 spent')
    expect(group.textContent).toContain('Start still hands every target to the AI worker')
    expect(screen.getByRole('button', { name: 'Pre-check the other 5 with AI…' })).toBeTruthy()
  })

  it('shows nothing for another work order, and no button once the check has started', () => {
    mount(order(null))
    expect(screen.queryByRole('group')).toBeNull()
    mount(order({ nothing: 1, work: 0, open: 1, spent_usd: 0 }, { state: 'started' }))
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
