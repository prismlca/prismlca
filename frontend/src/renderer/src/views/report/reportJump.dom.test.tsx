import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'
import { pendingReportJump, requestReportJump, useChapterJump, useReportJump } from './reportJump'

/**
 * "Open the Report page at this chapter", asked from outside the page: the page selects the report,
 * the chapter list scrolls to the row and marks it — and a target that cannot be shown is dropped
 * instead of firing on a later visit.
 */
afterEach(() => {
  // Leave no target behind for the next test: a jump for a model no page here shows.
  requestReportJump({ database: '∅', report: '∅' })
})

function page(over: Partial<Parameters<typeof useReportJump>[0]> = {}) {
  const showFull = vi.fn()
  const select = vi.fn()
  const reload = vi.fn()
  const props = { activeDb: 'Shampoo', listedFor: 'Shampoo', stored: [{ id: 'rep-1' }], ...over }
  const hook = renderHook((p: typeof props) => useReportJump({ ...p, reload, showFull, select }), {
    initialProps: props
  })
  return { showFull, select, reload, hook, props }
}

describe('a jump to a report chapter', () => {
  it('selects the report on the full-report tab and leaves the chapter to the list', () => {
    const p = page()
    act(() => requestReportJump({ database: 'Shampoo', report: 'rep-1', chapter: 'sec-a' }))
    expect(p.showFull).toHaveBeenCalled()
    expect(p.select).toHaveBeenCalledWith('rep-1')
    expect(pendingReportJump()).toMatchObject({ chapter: 'sec-a' })
  })

  it('is finished by the page alone when no chapter is named', () => {
    const p = page()
    act(() => requestReportJump({ database: 'Shampoo', report: 'rep-1' }))
    expect(p.select).toHaveBeenCalledWith('rep-1')
    expect(pendingReportJump()).toBeNull()
  })

  it('waits for the report list of the model it is for', () => {
    const p = page({ listedFor: null })
    act(() => requestReportJump({ database: 'Shampoo', report: 'rep-1' }))
    expect(p.select).not.toHaveBeenCalled()
    p.hook.rerender({ ...p.props, listedFor: 'Shampoo' })
    expect(p.select).toHaveBeenCalledWith('rep-1')
  })

  it('looks once for a report the list does not hold yet, then gives up', async () => {
    const p = page({ stored: [] })
    act(() => requestReportJump({ database: 'Shampoo', report: 'rep-new' }))
    expect(p.reload).toHaveBeenCalledTimes(1)
    // Still waiting for the list: the target is kept, not dropped.
    expect(pendingReportJump()).toMatchObject({ report: 'rep-new' })
    // The reloaded list has it: selected.
    p.hook.rerender({ ...p.props, stored: [{ id: 'rep-new' }] })
    expect(p.select).toHaveBeenCalledWith('rep-new')
    p.hook.unmount()

    const gone = page({ stored: [] })
    act(() => requestReportJump({ database: 'Shampoo', report: 'rep-gone', chapter: 'sec-a' }))
    // The list came back without it.
    await waitFor(() => expect(pendingReportJump()).toBeNull())
    expect(gone.reload).toHaveBeenCalledTimes(1)
    expect(gone.select).not.toHaveBeenCalled()
  })

  it('scrolls to the chapter row, marks it for a moment and is then spent', async () => {
    vi.useFakeTimers({
      toFake: ['setTimeout', 'clearTimeout', 'requestAnimationFrame', 'cancelAnimationFrame']
    })
    try {
      const row = document.createElement('div')
      row.scrollIntoView = vi.fn()
      const list = renderHook(() => useChapterJump('rep-1', ['sec-a', 'sec-b'], () => row))
      expect(list.result.current).toBeNull()
      act(() => requestReportJump({ database: 'Shampoo', report: 'rep-1', chapter: 'sec-a' }))
      expect(list.result.current).toBe('sec-a')
      expect(pendingReportJump()).toBeNull()
      act(() => vi.advanceTimersByTime(50))
      expect(row.scrollIntoView).toHaveBeenCalledWith({ block: 'center' })
      act(() => vi.advanceTimersByTime(3000))
      expect(list.result.current).toBeNull()
    } finally {
      vi.useRealTimers()
    }
  })

  it('leaves a target for another report, or a chapter the list does not show, alone', async () => {
    const rowOf = vi.fn(() => null)
    const list = renderHook(() => useChapterJump('rep-1', ['sec-a'], rowOf))
    act(() => requestReportJump({ database: 'Shampoo', report: 'rep-2', chapter: 'sec-a' }))
    act(() => requestReportJump({ database: 'Shampoo', report: 'rep-1', chapter: 'sec-zzz' }))
    await waitFor(() => expect(list.result.current).toBeNull())
    expect(rowOf).not.toHaveBeenCalled()
  })
})
