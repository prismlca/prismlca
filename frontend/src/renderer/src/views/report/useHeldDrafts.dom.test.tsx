import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook } from '@testing-library/react'
import useHeldDrafts from './useHeldDrafts'
import { ApiError } from '../../../../shared/backendError'
import type { StoredReportFull } from '../../lib/report/model'

const api = vi.hoisted(() => vi.fn())
vi.mock('../../lib/api', () => ({ api }))

const BASE = '/api/v1/report/one/db/rep-1'

function setup() {
  const props = {
    base: BASE,
    baseRef: { current: BASE },
    reportRef: {
      current: { sections: [{ id: 's1', kind: 'prose', title: 'Discussion' }] } as unknown as StoredReportFull
    },
    setWriting: vi.fn(),
    setNote: vi.fn(),
    setError: vi.fn(),
    load: vi.fn(async () => {}),
    loadStaleness: vi.fn(async () => null),
    onChanged: vi.fn()
  }
  const hook = renderHook(() => useHeldDrafts(props))
  act(() =>
    hook.result.current.setDrafts({
      s1: { text: 'A draft.', model: 'writer-x', snapshot_id: 'snap-1', expected_text_version: 'tv-1' }
    })
  )
  return { props, hook }
}

describe('a held draft and "Check & store"', () => {
  beforeEach(() => {
    api.mockReset()
    localStorage.clear()
  })

  it('hands back what the draft was written against', async () => {
    api.mockResolvedValue({ ok: true, stored: true, findings: [] })
    const { hook, props } = setup()
    await act(() => hook.result.current.storeDraft('s1'))
    expect(api).toHaveBeenCalledWith(
      'POST',
      `${BASE}/sections/s1/proposal`,
      expect.objectContaining({
        text: 'A draft.',
        store: true,
        snapshot_id: 'snap-1',
        expected_text_version: 'tv-1'
      })
    )
    expect(hook.result.current.drafts).toEqual({})
    expect(props.setError).not.toHaveBeenCalled()
  })

  it('keeps the draft and says what happened when the chapter changed since', async () => {
    api.mockRejectedValue(
      new ApiError('Section changed while this text was being prepared', 409, 'report_text_moved')
    )
    const { hook, props } = setup()
    await act(() => hook.result.current.storeDraft('s1'))
    expect(hook.result.current.drafts.s1.text).toBe('A draft.')
    // Said under the draft, as its reason — and kept with it, so a reload does not lose the answer.
    const [reason] = hook.result.current.findings.s1
    expect(reason.kind).toBe('draft_outdated')
    expect(reason.detail).toContain('earlier wording of “Discussion”')
    expect(reason.detail).toContain('The draft is kept')
    expect(props.setError).not.toHaveBeenCalled()
    // The list shows the wording that is stored now.
    expect(props.load).toHaveBeenCalled()
    expect(props.setWriting).toHaveBeenLastCalledWith(null)
  })

  it('keeps an edited draft bound to what it was written against', () => {
    const { hook } = setup()
    act(() => hook.result.current.setDraftText('s1', 'A draft, edited.'))
    expect(hook.result.current.drafts.s1).toMatchObject({
      text: 'A draft, edited.',
      review: null,
      snapshot_id: 'snap-1',
      expected_text_version: 'tv-1'
    })
  })
})
