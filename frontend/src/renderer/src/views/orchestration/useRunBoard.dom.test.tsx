import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'

/**
 * The run board reads one run at a time and folds the events that arrive meanwhile into one more read. That
 * read follows the run chosen now: a run chosen while the first read was under way is the one the board shows.
 */
const got: string[] = []
let lists = 0
let releaseFirst: (() => void) | null = null

vi.mock('./runApi', () => ({
  runApi: {
    list: vi.fn(async () => {
      lists += 1
      if (lists === 1) await new Promise<void>((resolve) => (releaseFirst = resolve))
      return {
        runs: [
          { id: 'latest', state: 'done' },
          { id: 'older', state: 'done' }
        ]
      }
    }),
    get: vi.fn(async (id: string) => {
      got.push(id)
      return { id, state: 'done', counts: {}, total: 0 }
    }),
    health: vi.fn(async () => null)
  }
}))

import { useRunBoard } from './useRunBoard'

afterEach(() => {
  got.length = 0
  lists = 0
  releaseFirst = null
})

describe('useRunBoard', () => {
  it('reads the run chosen during a read once that read is over, not the one chosen before', async () => {
    ;(window as unknown as { prism: unknown }).prism = {
      orchestration: {
        activeRun: vi.fn(async () => null),
        liveRun: vi.fn(async () => null),
        onRunChanged: vi.fn(() => () => {})
      }
    }
    const { result } = renderHook(() => useRunBoard('pf-1'))
    await waitFor(() => expect(releaseFirst).not.toBeNull()) // the first read waits for the list of runs
    act(() => result.current.choose('older'))
    await act(async () => releaseFirst?.())
    await waitFor(() => expect(result.current.run?.id).toBe('older'))
    expect(got).toEqual(['latest', 'older'])
  })
})
