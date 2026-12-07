import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { SAVE_AFTER_MS, useWorkOrderDraft } from './useWorkOrderDraft'
import type { Draft, WorkOrder } from './workOrderApi'

/**
 * A work order's draft is saved a moment after the last keystroke: to the order it was edited in, after the save
 * before it, without an answer for another order taking over the screen — and whatever acts on the order first
 * gets the order as saved.
 */
const update = vi.fn<(id: string, patch: Draft) => Promise<WorkOrder>>()

vi.mock('./workOrderApi', () => ({
  workOrderApi: { update: (id: string, patch: Draft) => update(id, patch) }
}))

const order = (id: string, extra: Partial<WorkOrder> = {}): WorkOrder =>
  ({
    id,
    title: id,
    selection: '',
    intent: '',
    plan: null,
    ambiguous: 'decide',
    dry_run_current: true,
    ...extra
  }) as WorkOrder

function later<T>() {
  let resolve!: (v: T) => void
  const promise = new Promise<T>((r) => (resolve = r))
  return { promise, resolve }
}

beforeEach(() => {
  vi.useFakeTimers()
  update.mockReset()
})
afterEach(() => vi.useRealTimers())

describe('the draft of a work order', () => {
  it('saves an edit to the order it was made in, though another is open by then', async () => {
    const a = later<WorkOrder>()
    update.mockImplementation((id, patch) =>
      id === 'A' ? a.promise : Promise.resolve(order(id, { title: String(patch.title) }))
    )
    const { result } = renderHook(() => useWorkOrderDraft(() => undefined))
    act(() => result.current.show(order('A')))
    act(() => result.current.edit({ selection: 'family = "Shampoo"' }))
    act(() => result.current.show(order('B')))
    act(() => result.current.edit({ title: 'Solar' }))
    await act(async () => {
      vi.advanceTimersByTime(SAVE_AFTER_MS)
    })
    expect(update.mock.calls[0]).toEqual(['A', { selection: 'family = "Shampoo"' }])
    // A's late answer does not replace the order now open.
    await act(async () => {
      a.resolve(order('A', { selection: 'family = "Shampoo"', dry_run_current: false }))
    })
    expect(update.mock.calls[1]).toEqual(['B', { title: 'Solar' }])
    expect(result.current.order?.id).toBe('B')
    expect(result.current.order?.title).toBe('Solar')
  })

  it('flush waits for a save on its way and gives the order as saved', async () => {
    const a = later<WorkOrder>()
    update.mockReturnValue(a.promise)
    const { result } = renderHook(() => useWorkOrderDraft(() => undefined))
    act(() => result.current.show(order('A')))
    act(() => result.current.edit({ selection: 'status = "accepted"' }))
    expect(result.current.dirty).toBe(true)
    await act(async () => {
      vi.advanceTimersByTime(SAVE_AFTER_MS)
    })
    expect(update).toHaveBeenCalledTimes(1)
    let flushed: WorkOrder | null = null
    const done = result.current.flush().then((o) => (flushed = o))
    await act(async () => {
      a.resolve(order('A', { selection: 'status = "accepted"', dry_run_current: false }))
      await done
    })
    expect(flushed).toMatchObject({ id: 'A', dry_run_current: false })
    expect(result.current.dirty).toBe(false)
  })

  it('keeps an edit whose save failed waiting, and saves it before anything acts on the order', async () => {
    update.mockRejectedValueOnce(new Error('Another run holds the workspace.'))
    update.mockImplementation((id, patch) => Promise.resolve(order(id, { ...patch, dry_run_current: false })))
    const errors: string[] = []
    const { result } = renderHook(() => useWorkOrderDraft((m) => errors.push(m)))
    act(() => result.current.show(order('A')))
    act(() => result.current.edit({ selection: 'status = "accepted"' }))
    await act(async () => {
      vi.advanceTimersByTime(SAVE_AFTER_MS)
    })
    expect(errors).toEqual(['Another run holds the workspace.'])
    expect(result.current.dirty).toBe(true) // Start stays locked
    let flushed: WorkOrder | null = null
    await act(async () => {
      flushed = await result.current.flush()
    })
    expect(update.mock.calls[1]).toEqual(['A', { selection: 'status = "accepted"' }])
    expect(flushed).toMatchObject({ id: 'A', selection: 'status = "accepted"', dry_run_current: false })
    expect(result.current.dirty).toBe(false)
  })
})
