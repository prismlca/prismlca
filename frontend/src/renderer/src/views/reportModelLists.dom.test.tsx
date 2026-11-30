import { beforeEach, describe, expect, it } from 'vitest'
import { act, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import Report from './Report'
import { renderWithPrism } from '../test/render'
import type { Routes } from '../test/prism'
import { fetchQuery, invalidate, resetQueryCache } from '../lib/server/useQuery'
import { invalidateModelCaches } from '../lib/server/modelCaches'
import { activitiesRoute } from '../lib/server/routes'

/**
 * The Report page's lists of the model's processes and scenarios follow the model while the page stays
 * mounted.
 *
 * The Workbench keeps the page mounted once it has been visited (a write run must not be forgotten), so a
 * list read once per model was the list of the first visit: a model whose first process was created on
 * the canvas afterwards kept "New report" disabled until the app was restarted.
 */

// The shared query cache outlives a component between mounts; each test starts cold.
beforeEach(() => {
  resetQueryCache()
  localStorage.clear()
})

function routes(db: string, state: { acts: { code: string; name: string }[]; scenarios: unknown[] }): Routes {
  return {
    [`GET /api/v1/model/activities/${db}`]: () => state.acts,
    [`GET /api/v1/model/reference/${db}`]: () => ({ candidates: state.acts.slice(0, 1) }),
    'GET /api/v1/scenarios': () => state.scenarios,
    'GET /api/v1/model/tag-groups/in-use': { groups: [] },
    [`GET /api/v1/report/list/${db}`]: { reports: [] },
    'GET /api/v1/report/templates': { templates: [] },
    [`GET /api/v1/views/${db}`]: { view: {} },
    'PUT /api/v1/views/:db': { ok: true }
  }
}

// The page listens for its own downloads; nothing here downloads.
const BRIDGE = { bridge: { onDownload: () => () => {} } }

describe('Report page → the model it is open on', () => {
  it('enables "New report" once the first process is created, without leaving the page', async () => {
    const state = { acts: [] as { code: string; name: string }[], scenarios: [] as unknown[] }
    renderWithPrism(<Report activeDb="empty-model" methods={[]} />, {
      routes: routes('empty-model', state),
      overrides: BRIDGE
    })

    const create = await screen.findByRole('button', { name: 'New report' })
    await waitFor(() => expect(create).toBeDisabled())

    // The canvas creates the model's first process; every model edit ends in this call.
    state.acts = [{ code: 'p1', name: 'Bottle' }]
    act(() => invalidateModelCaches())

    await waitFor(() => expect(screen.getByRole('button', { name: 'New report' })).toBeEnabled())
  })

  it('offers a process and a scenario created after the first visit in the short report', async () => {
    localStorage.setItem('prism.report.tab', JSON.stringify('short'))
    const state = { acts: [{ code: 'p1', name: 'Bottle' }], scenarios: [] as unknown[] }
    const user = userEvent.setup()
    renderWithPrism(<Report activeDb="growing-model" methods={[]} />, {
      routes: routes('growing-model', state),
      overrides: BRIDGE
    })
    const subject = await screen.findByRole('button', { name: /^Subject/ })
    if (subject.getAttribute('aria-expanded') !== 'true') await user.click(subject)
    const select = screen.getByRole('combobox', { name: 'Reference process' })
    await waitFor(() => expect(within(select).getAllByRole('option')).toHaveLength(1))
    expect(screen.queryByText('Compare with')).toBeNull()

    // Next door: a second process on the canvas, a scenario in the Scenarios editor.
    state.acts = [...state.acts, { code: 'p2', name: 'Cap' }]
    state.scenarios = [{ id: 'sc1', name: 'Recycled PET' }]
    act(() => invalidateModelCaches())

    await waitFor(() => expect(within(select).getByRole('option', { name: 'Cap' })).toBeInTheDocument())
    expect(await screen.findByRole('checkbox', { name: 'Recycled PET' })).not.toBeChecked()
  })

  it('keeps the chosen process while the list on show is older than the last edit', async () => {
    // The process was chosen when it existed; another page read the list before it did, and no page
    // subscribed to the list has refetched it since. The page mounts on that older list.
    const state = { acts: [{ code: 'p1', name: 'Bottle' }], scenarios: [] as unknown[] }
    renderWithPrism(<></>, { routes: routes('late-model', state), overrides: BRIDGE })
    await fetchQuery(activitiesRoute('late-model'))
    state.acts = [...state.acts, { code: 'p2', name: 'Cap' }]
    invalidate(activitiesRoute('late-model'))
    localStorage.setItem('prism.report.tab', JSON.stringify('short'))
    localStorage.setItem('prism.report.code', JSON.stringify('p2'))

    const user = userEvent.setup()
    const { prism } = renderWithPrism(<Report activeDb="late-model" methods={[]} />, {
      routes: routes('late-model', state),
      overrides: BRIDGE
    })
    const subject = await screen.findByRole('button', { name: /^Subject/ })
    if (subject.getAttribute('aria-expanded') !== 'true') await user.click(subject)
    const select = screen.getByRole('combobox', { name: 'Reference process' })
    await waitFor(() => expect(within(select).getByRole('option', { name: 'Cap' })).toBeInTheDocument())
    expect(select).toHaveValue('p2')
    // Nothing asked for a replacement: the older list was not taken as "the chosen process is gone".
    expect(prism.calls.filter((c) => c.path.includes('/model/reference/'))).toHaveLength(0)
  })
})
