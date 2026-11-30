import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { keepTyped, useOutsideEdits } from './useOutsideEdits'
import type { StoredReportFull } from '../../lib/report/model'

const api = vi.hoisted(() => vi.fn())
vi.mock('../../lib/api', () => ({ api }))

const BASE = '/api/v1/report/one/db/rep-1'

const report = (texts: Record<string, string>, version = 'v1'): StoredReportFull =>
  ({
    id: 'rep-1',
    sections: Object.entries(texts).map(([id, text]) => ({
      id,
      kind: 'prose',
      text,
      text_version: `${id}-${version}`
    }))
  }) as unknown as StoredReportFull

let listeners: Array<(ev: unknown) => void> = []
const editingChapter = vi.fn()

const loadStaleness = vi.fn(async () => null)

function setup(first: StoredReportFull, openId: string | null) {
  const reportRef = { current: first as StoredReportFull | null }
  return {
    reportRef,
    hook: renderHook(
      (p: { openId: string | null }) => {
        const [shown, setReport] = useState<StoredReportFull | null>(first)
        useOutsideEdits({
          database: 'db',
          reportId: 'rep-1',
          base: BASE,
          openId: p.openId,
          reportRef,
          setReport,
          loadStaleness
        })
        return { shown, setReport }
      },
      { initialProps: { openId } }
    )
  }
}

describe('report text changed from outside the page', () => {
  beforeEach(() => {
    api.mockReset()
    editingChapter.mockReset()
    loadStaleness.mockClear()
    listeners = []
    ;(window as unknown as { prism: unknown }).prism = {
      ai: { editingChapter },
      mcp: {
        onEvent: (cb: (ev: unknown) => void) => {
          listeners.push(cb)
          return () => (listeners = listeners.filter((l) => l !== cb))
        }
      }
    }
  })

  it('tells the app which chapter is open for editing, and when it no longer is', () => {
    const { hook } = setup(report({ a: 'One.', b: 'Two.' }), null)
    expect(editingChapter).not.toHaveBeenCalled()
    hook.rerender({ openId: 'b' })
    expect(editingChapter).toHaveBeenLastCalledWith(`${BASE}/sections/b`)
    hook.rerender({ openId: null })
    expect(editingChapter).toHaveBeenLastCalledWith(null)
  })

  it('takes a change to the shown report as soon as it is stored', async () => {
    const { hook, reportRef } = setup(report({ a: 'One.', b: 'Two.' }), null)
    api.mockResolvedValue(report({ a: 'One, edited from outside.', b: 'Two.' }, 'v2'))
    act(() => listeners.forEach((l) => l({ type: 'refresh', database: 'db', report: 'rep-1' })))
    await waitFor(() => expect(hook.result.current.shown?.sections[0].text).toBe('One, edited from outside.'))
    expect(api).toHaveBeenCalledWith('GET', BASE)
    expect(reportRef.current?.sections[0].text).toBe('One, edited from outside.')
    // The changed chapter waits for a release now: the page asks the check again.
    expect(loadStaleness).toHaveBeenCalledTimes(1)
  })

  it('keeps what the author is typing in the open chapter', async () => {
    const { hook } = setup(report({ a: 'One.', b: 'Two.' }), 'b')
    // Typed, not yet stored: the box holds it, the store still has "Two." under the version it was opened on.
    act(() =>
      hook.result.current.setReport((r) =>
        r
          ? { ...r, sections: r.sections.map((s) => (s.id === 'b' ? { ...s, text: 'Two, and more' } : s)) }
          : r
      )
    )
    api.mockResolvedValue(report({ a: 'One, edited from outside.', b: 'Two.' }, 'v2'))
    act(() => listeners.forEach((l) => l({ type: 'refresh', database: 'db', report: 'rep-1' })))
    await waitFor(() => expect(hook.result.current.shown?.sections[0].text).toBe('One, edited from outside.'))
    const open = hook.result.current.shown?.sections[1]
    expect(open?.text).toBe('Two, and more')
    expect(open?.text_version).toBe('b-v1')
  })

  it('leaves the page alone for another report, another model, or a change without a report', () => {
    setup(report({ a: 'One.' }), null)
    act(() =>
      listeners.forEach((l) => {
        l({ type: 'refresh', database: 'db', report: 'rep-2' })
        l({ type: 'refresh', database: 'other', report: 'rep-1' })
        l({ type: 'refresh', database: 'db' })
        l({ type: 'sessions', sessions: [] })
      })
    )
    expect(api).not.toHaveBeenCalled()
    expect(loadStaleness).not.toHaveBeenCalled()
  })

  it('keepTyped changes nothing when no chapter is open or the open one is gone', () => {
    const fresh = report({ a: 'New.' }, 'v2')
    expect(keepTyped(fresh, report({ a: 'Old.' }), null)).toBe(fresh)
    expect(keepTyped(fresh, report({ a: 'Old.' }), 'zz')).toBe(fresh)
    expect(keepTyped(fresh, null, 'a')).toBe(fresh)
  })
})
