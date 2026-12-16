import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, screen, waitFor } from '@testing-library/react'

import { setAS } from '../../lib/appSettings'
import { renderWithPrism } from '../../test/render'
import { ExperimentalFields } from './ExperimentalFields'

const chord = vi.hoisted(() => ({ calls: [] as Array<{ active: boolean; onMatch: () => void }> }))

vi.mock('../../lib/keyChord', async (original) => ({
  ...(await original<typeof import('../../lib/keyChord')>()),
  useKeyChord: (_digest: number, active: boolean, onMatch: () => void) => {
    chord.calls.push({ active, onMatch })
  }
}))

const ROUTES = { 'GET /api/v1/orchestration/data': () => ({ exists: false }) }

afterEach(() => {
  cleanup()
  setAS({ experimentalUnlocked: false, orchestrationEnabled: false })
  chord.calls = []
})

describe('the Experimental section', () => {
  it('is absent until unlocked, and then shows the switch', () => {
    renderWithPrism(<ExperimentalFields />, { routes: ROUTES })
    expect(screen.queryByRole('checkbox', { name: 'Orchestration mode' })).toBeNull()
    expect(chord.calls.at(-1)?.active).toBe(true)
    act(() => chord.calls.at(-1)!.onMatch())
    expect(screen.getByRole('checkbox', { name: 'Orchestration mode' })).toBeTruthy()
    expect(chord.calls.at(-1)?.active).toBe(false)
  })

  it('unlocks itself where the workspace already has data of the mode, which only using it creates', async () => {
    renderWithPrism(<ExperimentalFields />, {
      routes: { 'GET /api/v1/orchestration/data': () => ({ exists: true }) }
    })
    await waitFor(() => expect(screen.getByRole('checkbox', { name: 'Orchestration mode' })).toBeTruthy())
    expect(chord.calls.at(-1)?.active).toBe(false)
  })

  it('stays absent where the workspace has none', async () => {
    const view = renderWithPrism(<ExperimentalFields />, { routes: ROUTES })
    await waitFor(() => expect(view.prism.calls.map((c) => c.path)).toContain('/api/v1/orchestration/data'))
    await act(async () => undefined)
    expect(screen.queryByRole('checkbox', { name: 'Orchestration mode' })).toBeNull()
  })

  it('shows the switch whenever the setting says unlocked, and stops listening', () => {
    renderWithPrism(<ExperimentalFields />, { routes: ROUTES })
    act(() => setAS({ experimentalUnlocked: true }))
    expect(screen.getByRole('checkbox', { name: 'Orchestration mode' })).toBeTruthy()
    expect(chord.calls.at(-1)?.active).toBe(false)
  })
})
