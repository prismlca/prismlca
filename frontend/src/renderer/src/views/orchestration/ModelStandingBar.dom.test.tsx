import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, screen, waitFor } from '@testing-library/react'

import { setAS } from '../../lib/appSettings'
import { renderWithPrism } from '../../test/render'
import ModelStandingBar, { standingsChanged } from './ModelStandingBar'

/**
 * Above the canvas, a model a batch run built says where it stands before anyone changes it: waiting for review
 * or accepted, a change marks it outdated. After the change it says it is outdated, with the step. Nothing shows
 * with the mode switched off, for a model no run built, or for one a run is still building.
 */
const ROUTE = 'GET /api/v1/orchestration/model'
const BAR = 'Orchestration state of this model'
const PORTFOLIO = { id: 'pf', name: 'Drugstore' }
const PRODUCT = { id: 'p1', name: 'Shampoo Mild' }

function standing(state: string, reason: string | null = null): unknown {
  return { model: { state, stale_reason: reason, portfolio: PORTFOLIO, product: PRODUCT } }
}

function reads(view: { prism: { calls: { path: string }[] } }): number {
  return view.prism.calls.filter((c) => c.path.startsWith('/api/v1/orchestration/model?')).length
}

afterEach(() => setAS({ orchestrationEnabled: false }))

describe('the bar above the canvas', () => {
  it('says that a change outdates an accepted model, and once changed that it is outdated and why', async () => {
    let reply = standing('accepted')
    const view = renderWithPrism(<ModelStandingBar workspace="w" database="m-mild" rev={0} />, {
      routes: { [ROUTE]: () => reply }
    })
    act(() => setAS({ orchestrationEnabled: true }))
    const bar = await screen.findByLabelText(BAR)
    expect(bar.textContent).toBe(
      'This model is accepted in portfolio “Drugstore”: a change here marks it outdated, and “Back to review” in the review queue checks it again.'
    )
    expect(bar.getAttribute('title')).toBe('Built by a batch run for the product “Shampoo Mild”.')
    expect(view.prism.calls.map((c) => c.path)).toContain('/api/v1/orchestration/model?database=m-mild')

    // The edit went through; the workbench moves `rev` with every write to the model.
    const why = 'Changed outside a run: Set amount of ‘filling’ in ‘bottle’ to 0.07 kilogram (was 0.05).'
    reply = standing('stale', why)
    view.rerender(<ModelStandingBar workspace="w" database="m-mild" rev={1} />)
    await waitFor(() => expect(screen.getByLabelText(BAR).textContent).toContain('This model is outdated'))
    expect(screen.getByLabelText(BAR).textContent).toBe(
      `This model is outdated in portfolio “Drugstore”: “Back to review” in the review queue checks it again, unless only a new run answers what changed.${why}`
    )
    expect(screen.getByTitle(why).textContent).toBe(why)
  })

  it('says the same of a model waiting for review', async () => {
    renderWithPrism(<ModelStandingBar workspace="w" database="m-kids" rev={0} />, {
      routes: { [ROUTE]: standing('needs_review') }
    })
    act(() => setAS({ orchestrationEnabled: true }))
    expect((await screen.findByLabelText(BAR)).textContent).toBe(
      'This model waits for review in portfolio “Drugstore”: a change here marks it outdated, and “Back to review” in the review queue checks it again.'
    )
  })

  it('asks nothing and shows nothing with the mode switched off', async () => {
    const view = renderWithPrism(<ModelStandingBar workspace="w" database="m-mild" rev={0} />, {
      routes: { [ROUTE]: standing('accepted') }
    })
    view.rerender(<ModelStandingBar workspace="w" database="m-mild" rev={1} />)
    await act(async () => undefined)
    expect(screen.queryByLabelText(BAR)).toBeNull()
    expect(view.prism.calls.filter((c) => c.path.startsWith('/api/v1/orchestration'))).toEqual([])
  })

  it('shows nothing for a model no run built, one being built, a failed read or no open model', async () => {
    let reply: unknown = { model: null }
    const view = renderWithPrism(<ModelStandingBar workspace="w" database="loose" rev={0} />, {
      routes: { [ROUTE]: () => reply }
    })
    act(() => setAS({ orchestrationEnabled: true }))
    await waitFor(() => expect(view.prism.calls.length).toBeGreaterThan(0))
    expect(screen.queryByLabelText(BAR)).toBeNull()
    reply = standing('incomplete')
    view.rerender(<ModelStandingBar workspace="w" database="loose" rev={1} />)
    await waitFor(() => expect(view.prism.calls.filter((c) => c.path.includes('model?')).length).toBe(2))
    expect(screen.queryByLabelText(BAR)).toBeNull()
    reply = { status: 500, body: { error: { code: 'internal', message: 'Broken.' } } }
    view.rerender(<ModelStandingBar workspace="w" database="loose" rev={2} />)
    await waitFor(() => expect(view.prism.calls.filter((c) => c.path.includes('model?')).length).toBe(3))
    expect(screen.queryByLabelText(BAR)).toBeNull()
    view.rerender(<ModelStandingBar workspace="w" database={null} rev={3} />)
    await act(async () => undefined)
    expect(view.prism.calls.filter((c) => c.path.includes('model?')).length).toBe(3)
  })

  it('reads again for a model of the same name in another workspace', async () => {
    let reply = standing('accepted')
    const view = renderWithPrism(<ModelStandingBar workspace="w" database="m-mild" rev={0} />, {
      routes: { [ROUTE]: () => reply }
    })
    act(() => setAS({ orchestrationEnabled: true }))
    await screen.findByLabelText(BAR)
    reply = { model: null }
    view.rerender(<ModelStandingBar workspace="other" database="m-mild" rev={0} />)
    expect(screen.queryByLabelText(BAR)).toBeNull()
    await waitFor(() => expect(view.prism.calls.filter((c) => c.path.includes('model?')).length).toBe(2))
    expect(screen.queryByLabelText(BAR)).toBeNull()
  })

  it('reads again while a batch run reports steps, so a model it publishes gets its bar', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      let reply = standing('incomplete')
      let step: () => void = () => undefined
      const view = renderWithPrism(<ModelStandingBar workspace="w" database="m-new" rev={0} />, {
        routes: { [ROUTE]: () => reply },
        overrides: {
          orchestration: {
            onRunChanged: (fn: () => void) => {
              step = fn
              return () => undefined
            }
          }
        }
      })
      act(() => setAS({ orchestrationEnabled: true }))
      await waitFor(() => expect(reads(view)).toBe(1))
      expect(screen.queryByLabelText(BAR)).toBeNull() // being built
      reply = standing('needs_review')
      act(() => {
        step()
        step()
        step()
      })
      await act(async () => {
        vi.advanceTimersByTime(2000)
      })
      expect((await screen.findByLabelText(BAR)).textContent).toContain('waits for review')
      expect(reads(view)).toBe(2) // three steps of the run, one read
    } finally {
      vi.useRealTimers()
    }
  })

  it('reads again when the orchestration data is removed in Settings', async () => {
    let reply = standing('accepted')
    const view = renderWithPrism(<ModelStandingBar workspace="w" database="m-mild" rev={0} />, {
      routes: { [ROUTE]: () => reply }
    })
    act(() => setAS({ orchestrationEnabled: true }))
    await screen.findByLabelText(BAR)
    reply = { model: null }
    act(() => standingsChanged())
    await waitFor(() => expect(screen.queryByLabelText(BAR)).toBeNull())
    expect(reads(view)).toBe(2)
  })

  it('does not keep the last model’s bar over the next one while that one is read', async () => {
    let release: (v: unknown) => void = () => undefined
    const view = renderWithPrism(<ModelStandingBar workspace="w" database="m-mild" rev={0} />, {
      routes: {
        [ROUTE]: (_body: unknown, path: string) =>
          path.includes('m-mild') ? standing('accepted') : new Promise((r) => (release = r))
      }
    })
    act(() => setAS({ orchestrationEnabled: true }))
    await screen.findByLabelText(BAR)
    view.rerender(<ModelStandingBar workspace="w" database="other" rev={0} />)
    expect(screen.queryByLabelText(BAR)).toBeNull()
    await act(async () => release({ model: null }))
    expect(screen.queryByLabelText(BAR)).toBeNull()
  })
})
