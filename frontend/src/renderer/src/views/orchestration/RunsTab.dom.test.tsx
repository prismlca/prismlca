import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor, within } from '@testing-library/react'

import type { RunLive } from '../../../../shared/orchestration'
import { renderWithPrism } from '../../test/render'
import RunsTab from './RunsTab'

/**
 * The run board: a working run with what it has spent, holds back and can overrun, its products in hand
 * (a click opens the model's chat, Take over asks first), Pause, Stop now and Cancel remaining (asked
 * first); a paused run says why it waits and offers Resume; built pilots wait for their release, one row per
 * family, a family with a red light open, the reviewers' doubts about the run settings above them; Batch
 * health shows what the records say.
 */
const B = '/api/v1/orchestration'

const task = (id: string, name: string, state: string, extra: Record<string, unknown> = {}) => ({
  id,
  product_id: `p-${id}`,
  product_name: name,
  state,
  result: null,
  attempts: 1,
  chat_id: `chat-${id}`,
  database: name,
  binding_state: 'incomplete',
  cost_usd: 0.4,
  note: null,
  ...extra
})

const run = (state: string, extra: Record<string, unknown> = {}) => ({
  id: 'r1',
  title: 'Build Drugstore',
  state,
  spent_usd: 1.25,
  note: null,
  pause_rule: null,
  created_at: '2026-12-05T18:00:00Z',
  updated_at: '2026-12-05T18:00:00Z',
  limits: { workers: 4, budget_usd: 20, cap_usd: 4 },
  tasks: [task('t1', 'Shampoo Repair', 'running'), task('t2', 'Liquid soap', 'queued', { chat_id: null })],
  ...extra
})

/** The run as the backend answers the board: counts per state instead of its tasks, which come a page at a time. */
const asRead = (r: { tasks: Array<{ state: string }> }) => {
  const counts: Record<string, number> = {}
  for (const t of r.tasks) counts[t.state] = (counts[t.state] ?? 0) + 1
  return { ...r, tasks: undefined, counts, total: r.tasks.length }
}
const taskPage = (r: { tasks: unknown[] }) => ({
  tasks: r.tasks,
  total: r.tasks.length,
  offset: 0,
  limit: 100
})

const live: RunLive = {
  runId: 'r1',
  title: 'Build Drugstore',
  phase: 'working',
  why: null,
  workers: { started: 4, now: 3 },
  provider: 'anthropic',
  providerPauseMs: 0,
  budget: { usd: 20, spent: 1.25, heldBack: 3.9, surcharge: 0.5 },
  products: [
    {
      taskId: 't1',
      product: 'Shampoo Repair',
      chatId: 'chat-t1',
      database: 'Shampoo Repair',
      step: 'working',
      since: Date.now() - 65_000,
      costUsd: 0.4
    }
  ],
  waitingForBudget: ['Liquid soap']
}

const health = {
  counts: { running: 1, queued: 1 },
  gate_failures: [{ gate: 'health', message: 'An exchange has no amount.', times: 3 }],
  decisions: [{ question: 'Which fill volume?', products: 2 }],
  legs: [{ leg: 'research', requests: 4, cost_usd: 0.6, dearest_usd: 0.2 }],
  pause: null
}

const pilot = (id: string, product: string, family: string) => ({
  task_id: id,
  product_id: `p-${id}`,
  product,
  state: 'finished',
  result: 'done',
  note: null,
  database: product,
  chat_id: `chat-${id}`,
  binding_state: 'needs_review',
  cost_usd: 1.2,
  models: ['claude-sonnet'],
  reason: "The most complete data among its family's typical sizes.",
  finish_status: 'done',
  self_score: 80,
  summary: `${product}: bottle, formulation and transport.`,
  family
})

const pilotView = {
  summary: {
    run_id: 'r1',
    phase: 'pilots',
    state: 'interrupted',
    waiting_for_release: true,
    spent_usd: 2.4,
    families: [
      {
        family: 'Shampoo',
        released: false,
        followers: 3,
        knowledge: [
          {
            id: 'K-0001',
            version: 1,
            topic: 'Bottle material',
            statement: 'Shampoo bottles are HDPE.',
            scope: { family: 'Shampoo' },
            estimated: true
          }
        ],
        pilots: [pilot('t1', 'Shampoo Repair', 'Shampoo')]
      },
      {
        family: 'Soap',
        released: false,
        followers: 2,
        knowledge: [],
        pilots: [pilot('t2', 'Liquid soap', 'Soap')]
      }
    ],
    // What the pilots' reviewers doubted about the run's settings, once for the run.
    setting_doubts: {
      pilots: 2,
      read: 2,
      settings: [
        {
          name: 'Goal',
          tags: ['S1'],
          pilots: [
            {
              task_id: 't1',
              product: 'Shampoo Repair',
              family: 'Shampoo',
              doubts: [{ text: 'a public overview from estimated recipes', also: [] }]
            }
          ]
        }
      ],
      untagged: [],
      unread: []
    }
  },
  forecast: {
    families: [
      { family: 'Shampoo', followers: 3, perFollowerUsd: 1.2 },
      { family: 'Soap', followers: 2, perFollowerUsd: 1.2 }
    ],
    expectedUsd: 6,
    worstUsd: 7.5,
    leftUsd: 17.6,
    basis: 'From what the pilots cost, carried over to claude-sonnet, each follower at most $1.50.'
  }
}

function mount(opts: {
  state: string
  active: string | null
  extra?: Record<string, unknown>
  pilots?: unknown
}) {
  const calls = {
    pauseRun: vi.fn(async () => ({})),
    stopRun: vi.fn(async () => ({})),
    cancelRun: vi.fn(async () => ({})),
    resumeRun: vi.fn(async () => ({ runId: 'r1' })),
    takeOverTask: vi.fn(async () => ({})),
    retryTask: vi.fn(async () => ({})),
    previewRun: vi.fn(async (_portfolioId: string, _ids: string[]) => ({
      error: 'Not planned in this test.'
    })),
    runPilots: vi.fn(async () => (opts.pilots ?? pilotView) as typeof pilotView),
    releasePilots: vi.fn(async (_runId: string, _decisions: unknown) => ({ runId: 'r1' }))
  }
  const onGoToChat = vi.fn()
  const { prism } = renderWithPrism(<RunsTab portfolioId="pf" onGoToChat={onGoToChat} />, {
    routes: {
      [`GET ${B}/portfolios/pf/runs`]: { runs: [{ ...run(opts.state, opts.extra), tasks: 2, finished: 0 }] },
      [`GET ${B}/runs/r1/health`]: health,
      [`GET ${B}/runs/r1`]: asRead(run(opts.state, opts.extra)),
      [`GET ${B}/runs/r1/tasks`]: taskPage(run(opts.state, opts.extra)),
      // The pilots' lights: Shampoo's is red, so its family starts open.
      [`GET ${B}/portfolios/pf/scores`]: {
        scores: {
          'p-t1': { priority: 81, light: 'red', self_score: 80 },
          'p-t2': { priority: 12, light: 'green', self_score: 80 }
        },
        methods: []
      }
    },
    overrides: {
      orchestration: {
        activeRun: async () => opts.active,
        liveRun: async () => (opts.active ? live : null),
        ...calls
      }
    }
  })
  return { calls, onGoToChat, prism }
}

/** A run paused as its last pilots ended, its families waiting for the release. */
const waitingForRelease = {
  // Paused by a person as the last pilots ended: what it waits for is still the release.
  phase: 'pilots',
  pause_rule: 'user',
  waiting_for_release: true,
  note: 'The pilots are built. Look at them and release their families; the followers start then.',
  pilots: { total: 2, built: 2, families: 2, released: 0 }
}

describe('the run board', () => {
  it('shows a working run with its money, its products in hand and its operations', async () => {
    const { calls, onGoToChat } = mount({ state: 'running', active: 'r1' })
    const board = await screen.findByRole('region', { name: 'Run board' })
    await within(board).findByText('Being built now')
    const cost = within(board).getByRole('group', { name: 'Run cost' })
    expect(cost.textContent).toContain('$1.25 of $20.00')
    expect(within(cost).getByText('$3.90 held back · at most $1.50 over')).toBeTruthy()
    const atATime = within(board).getByRole('group', { name: 'Products at a time' })
    expect(atATime.textContent).toContain('3 of 4')
    expect(atATime.textContent).toContain('Fewer: the provider was overloaded')
    expect(within(board).getByRole('group', { name: 'Run progress' }).textContent).toContain(
      '0 of 2 finished'
    )

    const workers = within(board).getByRole('region', { name: 'Products being built' })
    expect(within(workers).getByText('Building')).toBeTruthy()
    expect(within(workers).getByText('1 min 5 s')).toBeTruthy()
    expect(within(workers).getByText(/^Waiting for budget: Liquid soap\./)).toBeTruthy()
    fireEvent.click(within(workers).getByRole('button', { name: 'Open the chat of Shampoo Repair' }))
    expect(onGoToChat).toHaveBeenCalledWith('Shampoo Repair', 'chat-t1')

    fireEvent.click(within(workers).getByRole('button', { name: 'Take over Shampoo Repair' }))
    const ask = await screen.findByRole('dialog')
    expect(within(ask).getByText(/The other products go on/)).toBeTruthy()
    fireEvent.click(within(ask).getByRole('button', { name: 'Take over' }))
    await waitFor(() => expect(calls.takeOverTask).toHaveBeenCalledWith('r1', 't1'))

    fireEvent.click(within(board).getByRole('button', { name: 'Pause batch run' }))
    await waitFor(() => expect(calls.pauseRun).toHaveBeenCalledWith('r1'))
    fireEvent.click(within(board).getByRole('button', { name: 'Stop batch run now' }))
    await waitFor(() => expect(calls.stopRun).toHaveBeenCalledWith('r1'))
    fireEvent.click(within(board).getByRole('button', { name: 'Cancel the rest of the batch run' }))
    fireEvent.click(
      within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel remaining' })
    )
    await waitFor(() => expect(calls.cancelRun).toHaveBeenCalledWith('r1'))
  })

  describe('a product that stopped before any attempt', () => {
    const stopped = {
      ...run('running').tasks[1],
      state: 'needs_attention',
      attempts: 0,
      note: 'The model “Shampoo” could not be copied as this product’s start: database is locked'
    }
    const tried = { ...run('running').tasks[0], state: 'needs_attention', attempts: 3 }
    const again = `Try ${stopped.product_name} again`

    it('is tried again in its run, and one a worker tried is not', async () => {
      const { calls } = mount({ state: 'interrupted', active: null, extra: { tasks: [tried, stopped] } })
      fireEvent.click(await screen.findByRole('button', { name: again }))
      await waitFor(() => expect(calls.retryTask).toHaveBeenCalledWith('r1', stopped.id))
      expect(screen.getAllByRole('button', { name: /^Try .* again$/ })).toHaveLength(1)
    })

    it('is asked about as a new run once its run has ended', async () => {
      const { calls } = mount({ state: 'done', active: null, extra: { tasks: [stopped] } })
      fireEvent.click(await screen.findByRole('button', { name: again }))
      await waitFor(() => expect(calls.previewRun).toHaveBeenCalledWith('pf', [stopped.product_id], []))
      expect(calls.retryTask).not.toHaveBeenCalled()
    })

    it('is left to the follow-up in a work order’s run', async () => {
      mount({ state: 'done', active: null, extra: { tasks: [stopped], kind: 'maintenance' } })
      await screen.findByText(stopped.note)
      expect(screen.queryByRole('button', { name: again })).toBeNull()
    })
  })

  it('says why a paused run waits and offers Resume', async () => {
    const { calls } = mount({
      state: 'interrupted',
      active: null,
      extra: { pause_rule: 'budget', note: 'The run’s budget of $20.00 cannot hold another product.' }
    })
    const board = await screen.findByRole('region', { name: 'Run board' })
    await within(board).findByText(/^Budget: The run’s budget of \$20\.00 cannot hold another product\.$/)
    expect(within(board).queryByRole('region', { name: 'Products being built' })).toBeNull()
    fireEvent.click(within(board).getByRole('button', { name: 'Resume batch run' }))
    await waitFor(() => expect(calls.resumeRun).toHaveBeenCalledWith('r1'))
  })

  it('shows built pilots for release instead of Resume, and releases what you chose', async () => {
    const { calls, onGoToChat } = mount({ state: 'interrupted', active: null, extra: waitingForRelease })
    const release = await screen.findByRole('region', { name: 'Pilot release' })
    expect(screen.queryByRole('button', { name: 'Resume batch run' })).toBeNull()
    expect(screen.getByRole('group', { name: 'Pilots' }).textContent).toContain(
      'All built: they wait for your release'
    )
    // One row per family with its figures; the family whose pilot has a red light is open.
    const shampoo = within(release).getByRole('rowgroup', { name: 'Family Shampoo' })
    expect(await within(shampoo).findAllByLabelText('Red, priority 81')).toHaveLength(2) // in its row and at its pilot
    expect(within(shampoo).getByText('≈ $3.60')).toBeTruthy()
    expect(
      within(shampoo).getByRole('button', { name: 'Pilots of Shampoo' }).getAttribute('aria-expanded')
    ).toBe('true')
    expect(within(shampoo).getByLabelText('Knowledge from the pilots of Shampoo').textContent).toContain(
      'Shampoo bottles are HDPE.'
    )
    // Above the families, once: what the reviewers doubted about the run's settings.
    expect(within(release).getByRole('button', { name: 'Doubts about Goal' }).textContent).toContain(
      'doubted in 1 of 2 pilots'
    )
    const soap = within(release).getByRole('rowgroup', { name: 'Family Soap' })
    expect(within(soap).queryByRole('button', { name: 'Open the pilot Liquid soap' })).toBeNull()
    fireEvent.click(within(soap).getByRole('button', { name: 'Pilots of Soap' }))
    expect(within(soap).getByRole('button', { name: 'Open the pilot Liquid soap' })).toBeTruthy()
    expect(within(soap).getByText('The pilots wrote no knowledge entry.')).toBeTruthy()
    fireEvent.click(within(shampoo).getByRole('button', { name: 'Open the pilot Shampoo Repair' }))
    expect(onGoToChat).toHaveBeenCalledWith('Shampoo Repair', 'chat-t1')
    expect(within(release).getByRole('status', { name: 'Followers forecast' }).textContent).toContain(
      'about $6.00, at most $7.50 · $17.60 of the budget left'
    )

    fireEvent.change(within(shampoo).getByLabelText('Playbook for Shampoo'), {
      target: { value: 'Bottles HDPE; caps PP.' }
    })
    fireEvent.click(within(release).getByRole('button', { name: 'Leave out Soap' }))
    // The forecast follows the choice: only the released family's followers.
    expect(within(release).getByRole('status', { name: 'Followers forecast' }).textContent).toContain(
      'about $3.60, at most $4.50'
    )
    expect(within(soap).getByText('cancelled')).toBeTruthy()
    fireEvent.click(within(release).getByRole('button', { name: 'Release 1 family and go on' }))
    await waitFor(() =>
      expect(calls.releasePilots).toHaveBeenCalledWith('r1', [
        { family: 'Shampoo', release: true, playbook: 'Bottles HDPE; caps PP.' },
        { family: 'Soap', release: false, playbook: '' }
      ])
    )
  })

  /** A run that releases its families itself: Shampoo and Deo went on, Soap's pilot failed. */
  const selfReleasing = {
    ...pilotView,
    summary: {
      ...pilotView.summary,
      automatic: true,
      waiting_for_release: false,
      families: [
        {
          ...pilotView.summary.families[0],
          family: 'Deo',
          released: true,
          released_by: 'auto',
          pilots: [{ ...pilot('t3', 'Deo Fresh', 'Deo'), blocking: [] }]
        },
        {
          ...pilotView.summary.families[0],
          released: true,
          released_by: 'auto',
          pilots: [{ ...pilot('t1', 'Shampoo Repair', 'Shampoo'), blocking: ['[F1] The bottle is missing.'] }]
        },
        {
          ...pilotView.summary.families[1],
          standing: 'held',
          reasons: [{ task_id: 't2', product: 'Liquid soap', why: 'its model could not be built' }]
        }
      ]
    }
  }
  const selfReleasingRun = {
    phase: 'pilots',
    waiting_for_release: false,
    pilots: { total: 3, built: 2, families: 3, released: 2, auto: 2, held: 1, automatic: true }
  }

  it('shows a run that releases itself its held families while it works, and what it let go, findings first', async () => {
    const { calls, onGoToChat } = mount({
      state: 'running',
      active: 'r1',
      extra: { ...selfReleasingRun, moved_on: ['profile (indicators)'] },
      pilots: selfReleasing
    })
    const release = await screen.findByRole('region', { name: 'Pilot release' })
    expect(screen.getByRole('group', { name: 'Pilots' }).textContent).toContain(
      '2 of 3 families released · 1 waits for you'
    )
    expect(within(release).getByText('Waits: Liquid soap – its model could not be built')).toBeTruthy()
    expect(within(release).queryByRole('rowgroup', { name: 'Family Shampoo' })).toBeNull()
    // Nothing is decided beforehand: the button waits for a choice.
    const go = within(release).getByRole('button', { name: 'Choose what to release' }) as HTMLButtonElement
    expect(go.disabled).toBe(true)
    fireEvent.click(within(release).getByRole('button', { name: 'Release Soap' }))
    fireEvent.click(within(release).getByRole('button', { name: 'Release 1 family' }))
    await waitFor(() =>
      expect(calls.releasePilots).toHaveBeenCalledWith('r1', [
        { family: 'Soap', release: true, playbook: '' }
      ])
    )

    const auto = screen.getByRole('region', { name: 'Released automatically' })
    expect(auto.textContent).toContain('2 families · 1 with a blocking finding in a pilot')
    const rows = within(auto).getAllByRole('row').slice(1)
    expect(rows.map((r) => r.querySelector('td')?.textContent)).toEqual(['Shampoo', 'Deo'])
    expect(within(rows[0]).getByText('[F1] The bottle is missing.')).toBeTruthy()
    fireEvent.click(within(auto).getByRole('button', { name: 'Open the pilot Shampoo Repair' }))
    expect(onGoToChat).toHaveBeenCalledWith('Shampoo Repair', 'chat-t1')
  })

  it('sends a pilot back with what should change, and needs that said', async () => {
    const back = { refused: null, outdated: false, open: false, revisions: [] }
    const [shampoo, soap] = pilotView.summary.families
    const { calls } = mount({
      state: 'interrupted',
      active: null,
      extra: waitingForRelease,
      pilots: {
        forecast: { ...pilotView.forecast, pilotCapUsd: 5 },
        summary: {
          ...pilotView.summary,
          families: [
            { ...shampoo, pilots: [{ ...shampoo.pilots[0], revise: back }] },
            { ...soap, pilots: [{ ...soap.pilots[0], revise: { ...back, refused: 'It has no model.' } }] }
          ]
        }
      }
    })
    const release = await screen.findByRole('region', { name: 'Pilot release' })
    const cannot = within(release).getByRole('button', { name: 'Revise Soap' }) as HTMLButtonElement
    expect([cannot.disabled, cannot.title]).toEqual([true, 'It has no model.'])
    fireEvent.click(within(release).getByRole('button', { name: 'Revise Shampoo' }))
    // Nothing said yet: the family is not decided.
    expect(within(release).getByText('Write what should change in the pilot to revise.')).toBeTruthy()
    expect(within(release).getByRole('button', { name: 'Release 1 family and go on' })).toBeTruthy()
    fireEvent.change(within(release).getByLabelText('What should change in Shampoo Repair'), {
      target: { value: 'The bottle is PET.' }
    })
    expect(within(release).getByRole('status', { name: 'Revision cost' }).textContent).toContain(
      '1 pilot, with a new cap of $5.00'
    )
    fireEvent.click(
      within(release).getByRole('button', { name: 'Release 1 family, revise 1 pilot and go on' })
    )
    await waitFor(() =>
      expect(calls.releasePilots).toHaveBeenCalledWith('r1', [
        { family: 'Shampoo', revise: [{ task_id: 't1', note: 'The bottle is PET.' }] },
        { family: 'Soap', release: true, playbook: '' }
      ])
    )
  })

  it('shows a pilot being revised without a decision, and an outdated one goes back without a note', async () => {
    const [shampoo, soap] = pilotView.summary.families
    const asked = [{ at: '2026-12-20T19:00:00Z', note: 'The bottle is PET.' }]
    const { calls } = mount({
      state: 'running',
      active: 'r1',
      extra: selfReleasingRun,
      pilots: {
        ...pilotView,
        summary: {
          ...pilotView.summary,
          automatic: true,
          families: [
            {
              ...shampoo,
              standing: 'open',
              pilots: [
                {
                  ...shampoo.pilots[0],
                  revise: { refused: 'x', outdated: false, open: true, revisions: asked }
                }
              ]
            },
            {
              ...soap,
              standing: 'held',
              pilots: [
                { ...soap.pilots[0], revise: { refused: null, outdated: true, open: false, revisions: [] } }
              ]
            }
          ]
        }
      }
    })
    const release = await screen.findByRole('region', { name: 'Pilot release' })
    const row = within(release).getByRole('rowgroup', { name: 'Family Shampoo' })
    expect(within(row).getByText('Being revised')).toBeTruthy()
    expect(within(row).queryByRole('button', { name: 'Release Shampoo' })).toBeNull()
    fireEvent.click(within(release).getByRole('button', { name: 'Revise Soap' }))
    expect(within(release).getByLabelText(/^Bring Liquid soap up to date/)).toBeTruthy()
    fireEvent.click(within(release).getByRole('button', { name: 'Revise 1 pilot' }))
    await waitFor(() =>
      expect(calls.releasePilots).toHaveBeenCalledWith('r1', [
        { family: 'Soap', revise: [{ task_id: 't2', note: '' }] }
      ])
    )
  })

  it('offers Resume, not the release, to a paused run that has more to do than wait for you', async () => {
    mount({
      state: 'interrupted',
      active: null,
      extra: { ...selfReleasingRun, pause_rule: 'budget' },
      pilots: selfReleasing
    })
    expect(await screen.findByRole('button', { name: 'Resume batch run' })).toBeTruthy()
    const release = await screen.findByRole('region', { name: 'Pilot release' })
    fireEvent.click(within(release).getByRole('button', { name: 'Leave out Soap' }))
    expect(within(release).getByRole('button', { name: 'Leave out 1 family' })).toBeTruthy()
  })

  it('asks before the release when the profile changed since the run started', async () => {
    // The followers would be built on the profile the run started with, and published outdated.
    const extra = { ...waitingForRelease, moved_on: ['profile (indicators)', 'fixed rules (R2 changed)'] }
    const { calls } = mount({ state: 'interrupted', active: null, extra })
    const release = await screen.findByRole('region', { name: 'Pilot release' })
    fireEvent.click(await within(release).findByRole('button', { name: 'Release 2 families and go on' }))
    const dialog = await screen.findByRole('dialog', { name: 'Release on the old profile and rules?' })
    expect(dialog.textContent).toContain(
      'Since this run started, the profile (indicators) and the fixed rules (R2 changed) changed.'
    )
    expect(dialog.textContent).toContain(
      'Its pilots are built anew too, and playbooks written here are not kept.'
    )
    expect(calls.releasePilots).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Release anyway' }))
    await waitFor(() => expect(calls.releasePilots).toHaveBeenCalled())
  })

  it('says when the review lights cannot be read, and reads them again on Try again', async () => {
    const { prism } = mount({ state: 'interrupted', active: null, extra: waitingForRelease })
    let fail = true
    prism.setRoute(`GET ${B}/portfolios/pf/scores`, () =>
      fail
        ? { status: 500, body: { error: { message: 'busy' } } }
        : { scores: { 'p-t1': { priority: 81, light: 'red' } }, methods: [] }
    )
    const release = await screen.findByRole('region', { name: 'Pilot release' })
    const alert = await within(release).findByRole('alert')
    expect(alert.textContent).toContain('The review lights could not be read')
    fail = false
    fireEvent.click(within(alert).getByRole('button', { name: 'Try again' }))
    await waitFor(() => expect(within(release).queryByRole('alert')).toBeNull())
    // The red light read now opens its family.
    expect(
      await within(release).findByRole('table', { name: 'Knowledge from the pilots of Shampoo' })
    ).toBeTruthy()
  })

  it('says a pause of yours once', async () => {
    mount({ state: 'interrupted', active: null, extra: { pause_rule: 'user', note: 'Paused by you.' } })
    const board = await screen.findByRole('region', { name: 'Run board' })
    expect((await within(board).findByText(/Paused by you/)).textContent).toBe('Paused by you.')
  })

  it('shows what the records say across products, and every product of the run', async () => {
    mount({ state: 'interrupted', active: null })
    const health = await screen.findByRole('region', { name: 'Batch health' })
    expect(within(health).getByText('An exchange has no amount.')).toBeTruthy()
    const questions = within(health).getByRole('table', { name: 'Open questions' })
    expect(within(questions).getByText('Which fill volume?').closest('tr')?.textContent).toBe(
      '2Which fill volume?'
    )
    expect(within(health).getByRole('table', { name: 'Cost per part of a turn' }).textContent).toContain(
      'Research'
    )
    const table = screen.getByRole('table', { name: 'Products of the batch run' })
    expect(within(table).getByRole('button', { name: 'Open the chat of Shampoo Repair' })).toBeTruthy()
    expect(within(table).getByRole('button', { name: 'Take over Liquid soap' })).toBeTruthy()
  })

  it('says how to start when the portfolio has no run', async () => {
    renderWithPrism(<RunsTab portfolioId="pf" onGoToChat={() => {}} />, {
      routes: { [`GET ${B}/portfolios/pf/runs`]: { runs: [] } }
    })
    expect(await screen.findByText(/No batch run yet/)).toBeTruthy()
  })
})
