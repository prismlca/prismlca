import { beforeEach, describe, expect, it, vi } from 'vitest'

import type { ChatTurnContext, ChatTurnRequest, ChatTurnResult } from '../ai/chatTurn'
import type { ToolCtx } from '../ai/tools'
import { fakeBackend, Refusal, type Seen } from './test/fakeBackend'

/**
 * A batch run end to end against a scripted backend, the chat turn replaced by a script that plays the
 * worker: one product built and published for review; a worker that answers without finishing; Stop,
 * Take over and the mode switched off in the middle of a turn. What has to hold: the run holds the
 * workspace for exactly as long as it works, drives the task's chat meanwhile, never gates or publishes
 * an attempt that did not finish with "done", and leaves a stopped task waiting instead of repeating it.
 */
const settings = { orchestrationEnabled: true, model: '', webSearchEnabled: true }
vi.mock('../settings', () => ({ getSettings: () => settings }))
/** The provider Settings has chosen, and the one a run is bound to while it awaits. */
const provider: { chosen: string; bound: string | null } = { chosen: 'anthropic', bound: null }
const activeProvider = (): string => provider.bound ?? provider.chosen
vi.mock('../ipc/shared', () => ({
  modelForActive: (id?: string) => (id?.startsWith(`${activeProvider()}/`) ? id : '')
}))
vi.mock('../ai/providers/state', () => ({
  getActiveProvider: activeProvider,
  runWithProvider: async (p: string, fn: () => Promise<unknown>) => {
    const was = provider.bound
    provider.bound = p
    try {
      return await fn()
    } finally {
      provider.bound = was
    }
  }
}))
type Script = (
  req: ChatTurnRequest,
  controller: AbortController,
  ctx: ChatTurnContext
) => Promise<ChatTurnResult>
const turn: { script: Script; calls: Array<{ req: ChatTurnRequest; ctx: ChatTurnContext }> } = {
  script: async () => ({ ok: true, persisted: true }),
  calls: []
}
vi.mock('../ai/chatTurn', () => ({
  runChatTurn: (req: ChatTurnRequest, controller: AbortController, ctx: ChatTurnContext) => {
    turn.calls.push({ req, ctx })
    return turn.script(req, controller, ctx)
  }
}))
const gated: string[] = []
vi.mock('./gates', () => ({
  runGates: async () => {
    gated.push('gates')
    return { passed: true, first: null, gates: [] }
  }
}))

const { RunHost } = await import('../ai/runHost')
const { activeRunId, batchRunning, startRun, stopRun } = await import('./scheduler')
const { outsideRun } = await import('./referenceResearch')
const { OFF, orchestrationSwitched } = await import('./runs')

const answered = (cost = 0.2): ChatTurnResult =>
  ({ ok: true, persisted: true, result: { outcome: 'answered', cost } }) as unknown as ChatTurnResult

/** The worker calls finish, as the model would through its tool. */
async function finish(ctx: ChatTurnContext, status = 'done'): Promise<void> {
  const tool = ctx.policy!.tools!.orchestration
  await tool.run({ action: 'finish', status, summary: 'Built.', self_score: 60, self_reason: 'ok' }, {
    activeDb: 'Shampoo'
  } as unknown as ToolCtx)
}

/** Resolves when the turn is aborted, like a turn stopped mid-way. */
const untilAborted = (controller: AbortController): Promise<ChatTurnResult> =>
  new Promise((resolve) =>
    controller.signal.addEventListener('abort', () =>
      resolve({
        ok: true,
        persisted: true,
        result: { outcome: 'stopped', cost: 0.1 }
      } as unknown as ChatTurnResult)
    )
  )

interface World {
  run: { state: string; note?: string; rule?: string; spent: number }
  task: { state: string; lease: number; attempts: number; chat_id: string | null; cost: number }
  finish: Record<string, string>
  binding: { database: string; birth: string; state: string } | null
  held: string | null
  /** Models handed to the person while the run held the workspace: `database:chat`. */
  handedOver: string[]
  /** Reading the briefing fails, as a backend error would. */
  failBriefing?: boolean
  /** The knowledge entries the briefing lists. */
  knowledge?: Array<Record<string, unknown>>
  /** The profile's allowed sources; unset is the default (all of them). */
  sources?: string[]
  /** A person sent the model back before the family's release. */
  revision?: Record<string, unknown>
}

function world() {
  const w: World = {
    run: { state: 'running', spent: 0 },
    task: { state: 'queued', lease: 0, attempts: 0, chat_id: null, cost: 0 },
    finish: {},
    binding: null,
    held: null,
    handedOver: []
  }
  const taskRecord = () => ({
    id: 't-1',
    run_id: 'run-1',
    product_id: 'p-1',
    product_name: 'Shampoo',
    state: w.task.state,
    result: null,
    attempts: w.task.attempts,
    lease: w.task.lease,
    chat_id: w.task.chat_id,
    database: w.binding?.database ?? null,
    binding_state: w.binding?.state ?? null,
    cost_usd: w.task.cost,
    note: null
  })
  const O = '/api/v1/orchestration'
  const briefing = () => ({
    run: { id: 'run-1', title: 'Build models', settings: {} },
    task: { id: 't-1', attempts: w.task.attempts, chat_id: w.task.chat_id },
    product: { id: 'p-1', key: 'A', revision: 'r', fields: { name: 'Shampoo' }, provenance: {} },
    profile: {
      rev: 1,
      body: {
        background: { database: 'bg' },
        methods: [['m']],
        cost_cap_per_product_usd: { pilot: 4 },
        roles: { review: 'anthropic/reviewer' },
        ...(w.sources ? { allowed_sources: w.sources } : {})
      }
    },
    rules: { rev: 0, rules: [], skills: [] },
    family: { key: null, path: [] },
    knowledge: w.knowledge ?? [],
    revision: w.revision ?? null,
    previous_attempt: w.task.attempts
      ? {
          id: `a-${w.task.attempts}`,
          n: w.task.attempts,
          turn_id: 'orc-x',
          state: 'ended',
          outcome: 'answered',
          finish_status: w.finish[`a-${w.task.attempts}`] ?? null,
          finish: null,
          gate_report: null,
          answers: []
        }
      : null
  })
  const backend = fakeBackend({
    'POST /api/v1/reservation/acquire': () => {
      if (w.held) throw new Refusal(409, 'held')
      return { token: (w.held = 'tok') }
    },
    'POST /api/v1/reservation/release': () => ({ released: !!(w.held = null) || true }),
    'POST /api/v1/reservation/chats': () => ({ ok: true }),
    'POST /api/v1/reservation/hand-over': (b) => {
      w.handedOver.push(`${b.database}:${b.chat_id}`)
      return { ok: true }
    },
    [`GET ${O}/runs/run-1`]: () => ({
      id: 'run-1',
      title: 'Build models',
      state: w.run.state,
      spent_usd: w.run.spent,
      limits: { workers: 4, budget_usd: 0, cap_usd: 4 },
      tasks: [taskRecord()]
    }),
    [`GET ${O}/runs/run-1/health`]: () => ({ pause: null }),
    [`POST ${O}/runs/run-1/next`]: () => {
      if (w.run.state !== 'running' || w.task.state !== 'queued') {
        // As the backend: a product stopped on its own keeps the run waiting, otherwise it is done.
        if (w.run.state === 'running' && !['provisioning', 'running', 'gating'].includes(w.task.state))
          w.run.state = w.task.state === 'interrupted' ? 'interrupted' : 'done'
        return { task: null }
      }
      w.task.state = 'provisioning'
      w.task.lease += 1
      return { task: taskRecord() }
    },
    [`POST ${O}/runs/run-1/state`]: (b) => {
      w.run.state = b.to
      w.run.note = b.note
      w.run.rule = b.rule
      if (b.to === 'interrupted' && w.task.state === 'queued') w.task.state = 'interrupted'
      return { id: 'run-1', state: b.to }
    },
    [`GET ${O}/tasks/t-1/briefing`]: () => {
      if (w.failBriefing) throw new Refusal(500, 'The briefing could not be read.')
      return briefing()
    },
    [`POST ${O}/tasks/t-1/start`]: () => ({
      strategy: 'new',
      reason: 'A pilot is built from its data alone.'
    }),
    [`GET ${O}/tasks/t-1/binding`]: () => ({ binding: w.binding }),
    [`GET ${O}/tasks/t-1/assumptions`]: () => ({ assumptions: [] }),
    [`POST ${O}/tasks/t-1/operations`]: (b) => ({
      id: 'op-1',
      target: b.target,
      state: 'planned',
      resumed: false
    }),
    [`POST ${O}/operations/op-1/close`]: () => ({ closed: true }),
    'GET /api/v1/databases': () => [],
    'GET /api/v1/orchestration/model-names': () => ({ names: [] }),
    'GET /api/v1/databases/born/': () => ({ database: w.binding ? w.binding.database : null }),
    'POST /api/v1/databases/foreground': () => ({}),
    'POST /api/v1/study': () => ({}),
    [`POST ${O}/tasks/t-1/bind`]: (b) => {
      w.binding = { database: b.database, birth: b.birth, state: 'incomplete' }
      return { id: 'b-1', created: true }
    },
    'POST /api/v1/ai/chats/': () => ({ id: 'chat-1' }),
    'GET /api/v1/ai/chats/': () => ({ messages: [] }),
    'GET /api/v1/model/graph/': () => ({ nodes: [], edges: [] }),
    'GET /api/v1/model/reference/': () => ({ candidates: [] }),
    'GET /api/v1/params': () => [],
    'GET /api/v1/model/audit': () => [],
    [`POST ${O}/tasks/t-1/attempts`]: (b) => {
      w.task.attempts += 1
      w.task.state = 'running'
      w.task.chat_id = b.chat_id
      return { id: `a-${w.task.attempts}`, n: w.task.attempts, turn_id: b.turn_id }
    },
    [`POST ${O}/attempts/`]: (b, path) => {
      const id = path.split('/')[5]
      if (path.endsWith('/ledger')) return { booked: true, spent_usd: w.run.spent }
      if (path.endsWith('/finish')) {
        w.finish[id] ??= b.status
        return { recorded: true, status: b.status }
      }
      w.task.cost += b.cost_usd
      w.run.spent += b.cost_usd
      return { ended: true, finish_status: w.finish[id] ?? null }
    },
    [`POST ${O}/tasks/t-1/after-turn`]: (b) => {
      const status = w.finish[b.attempt_id]
      w.task.state = status === 'done' ? 'gating' : w.task.attempts >= 3 ? 'needs_attention' : 'queued'
      return { state: w.task.state, moved: true }
    },
    [`POST ${O}/tasks/t-1/move`]: (b) => {
      const moved = b.lease === w.task.lease && b.expect.includes(w.task.state)
      if (moved) w.task.state = b.to
      return { moved }
    },
    [`POST ${O}/tasks/t-1/publish`]: () => {
      w.task.state = 'finished'
      w.binding!.state = 'needs_review'
      return { binding_state: 'needs_review', changed: [] }
    },
    [`POST ${O}/tasks/t-1/take-over`]: () => {
      w.task.state = 'taken_over'
      return taskRecord()
    }
  })
  return { w, ...backend }
}

let drivers: Array<[string, unknown]> = []
let host: InstanceType<typeof RunHost>

let events: unknown[] = []

const start = async (
  api: ReturnType<typeof world>['api'],
  over: { getSkills?: () => Promise<never[]> } = {}
): Promise<string | null> =>
  startRun(
    {
      apiRequest: api,
      host,
      emit: (ev) => events.push(ev),
      recordUsage: () => {},
      getSkills: over.getSkills ?? (async () => []),
      notify: () => {}
    },
    'run-1'
  )

const settled = (): Promise<void> => vi.waitFor(() => expect(activeRunId()).toBeNull())
const orchestrationWrites = (seen: Seen[]): Seen[] =>
  seen.filter((s) => s.method === 'POST' && s.path.startsWith('/api/v1/orchestration'))

beforeEach(() => {
  settings.orchestrationEnabled = true
  provider.chosen = 'anthropic'
  turn.calls = []
  gated.length = 0
  drivers = []
  events = []
  host = new RunHost(new Map(), (chatId, driver) => drivers.push([chatId, driver]))
})

describe('a batch run', () => {
  it('builds one product from its briefing to a model waiting for review, nobody at the window', async () => {
    const { w, api, seen } = world()
    turn.script = async (_req, _c, ctx) => {
      await finish(ctx)
      return answered()
    }
    expect(await start(api)).toBeNull()
    await settled()
    expect(w.task.state).toBe('finished')
    expect(w.binding?.state).toBe('needs_review')
    expect(w.run.state).toBe('done')
    expect(w.held).toBeNull()
    expect(gated).toEqual(['gates'])
    const { req, ctx } = turn.calls[0]
    expect(ctx.interaction).toBe('unattended')
    expect(ctx.storeUserMessage).toBe(true)
    expect(req.userText).toContain('You are building the life-cycle model of ONE product')
    expect(req.maxCostUsd).toBe(4)
    expect(req.reviewModel).toBe('anthropic/reviewer')
    // Its searches stay in the profile's background, not every background installed.
    expect(req.backgroundDbs).toEqual(['bg'])
    // Every write of the run carries its token; the chat was driven while it worked and handed back after.
    for (const s of orchestrationWrites(seen)) expect(s.headers?.['X-Prism-Reservation']).toBe('tok')
    expect(drivers[0][0]).toBe('chat-1')
    expect(drivers.at(-1)).toEqual(['chat-1', null])
    // The window lists the new model before the worker's first edit.
    expect(events[0]).toMatchObject({ chatId: 'chat-1', type: 'refresh', graph: false })
    expect((events[0] as { database?: string }).database).toBe(w.binding?.database)
  })

  it('publishes the model with the knowledge entries its worker was shown', async () => {
    const { w, api, seen } = world()
    w.knowledge = [{ id: 'K-0001', version: 2, topic: 'Cap', statement: 'Caps are PP.', scope: {} }]
    turn.script = async (_req, _c, ctx) => {
      await finish(ctx)
      return answered()
    }
    await start(api)
    await settled()
    const publish = seen.find((s) => s.path.endsWith('/publish'))
    expect((publish?.body as { shown: unknown }).shown).toEqual([{ id: 'K-0001', version: 2 }])
  })

  it('works on a model sent back for revision with its cap anew, past the attempt that had ended it', async () => {
    const { w, api, seen } = world()
    w.task.attempts = 1
    w.task.cost = 3.9
    w.finish = { 'a-1': 'deferred' }
    const entry = { id: 'K-0001', version: 2, topic: 'Cap', statement: 'Caps are PP.', scope: {} }
    const entries = [{ ...entry, used: 1, was: 'Caps are PE.', how: null, withdrawn: null }]
    w.revision = { note: 'The cap is PP.', after: 1, spent: 3.9, complete: true, entries }
    turn.script = async (_req, _c, ctx) => {
      const answer = { id: 'K-0001', version: 2, result: 'applied', reason: 'PP now.' }
      await ctx.policy!.tools!.orchestration.run(
        {
          action: 'finish',
          status: 'done',
          summary: 'Cap set to PP.',
          self_score: 60,
          self_reason: 'ok',
          knowledge: [answer]
        },
        { activeDb: 'Shampoo' } as unknown as ToolCtx
      )
      return answered()
    }
    await start(api)
    await settled()
    expect(turn.calls).toHaveLength(1)
    expect(turn.calls[0].req.maxCostUsd).toBe(4)
    expect(turn.calls[0].req.userText).toContain('Their note: The cap is PP.')
    const sent = seen.find((s) => s.path.endsWith('/finish'))
    expect((sent?.body as { knowledge: unknown[] }).knowledge).toHaveLength(1)
    expect(w.task.state).toBe('finished')
  })

  it('publishes none of them where the profile keeps the knowledge base from its workers', async () => {
    const { w, api, seen } = world()
    w.knowledge = [{ id: 'K-0001', version: 2, topic: 'Cap', statement: 'Caps are PP.', scope: {} }]
    w.sources = ['product data', 'background database']
    turn.script = async (_req, _c, ctx) => {
      await finish(ctx)
      return answered()
    }
    await start(api)
    await settled()
    const publish = seen.find((s) => s.path.endsWith('/publish'))
    expect((publish?.body as { shown: unknown }).shown).toEqual([])
  })

  it('never gates or publishes an attempt that answered without finishing', async () => {
    const { w, api, seen } = world()
    turn.script = async () => answered()
    await start(api)
    await settled()
    expect(gated).toEqual([])
    expect(seen.some((s) => s.path.endsWith('/publish'))).toBe(false)
    expect(w.task.attempts).toBe(3)
    expect(w.task.state).toBe('needs_attention')
    // The follow-ups were told what the model holds now and what the last attempt left.
    expect(turn.calls[1].req.userText).toContain('<previous_attempt n="1">')
    expect(turn.calls[1].req.userText).toContain('<model_now>')
  })

  it('Stop pauses the task where it is: no gate, no repeat, the workspace free', async () => {
    const { w, api, seen } = world()
    turn.script = (_req, controller) => untilAborted(controller)
    await start(api)
    await vi.waitFor(() => expect(turn.calls).toHaveLength(1))
    expect(await stopRun('run-1')).toBe(true)
    expect(activeRunId()).toBeNull()
    expect(w.task.state).toBe('interrupted')
    expect(w.run.state).toBe('interrupted')
    expect(w.held).toBeNull()
    expect(gated).toEqual([])
    expect(turn.calls).toHaveLength(1)
    expect(seen.some((s) => s.path.endsWith('/foreground'))).toBe(true)
    expect(host.driverOf('chat-1')).toBeNull()
  })

  it('the chat’s Stop is the run’s, and a finish made before it still stands', async () => {
    const { w, api } = world()
    turn.script = async (_req, controller, ctx) => {
      await finish(ctx)
      return untilAborted(controller)
    }
    await start(api)
    await vi.waitFor(() => expect(host.driverOf('chat-1')).not.toBeNull())
    await vi.waitFor(() => expect(Object.keys(w.finish)).toHaveLength(1))
    await host.stop('chat-1')
    await settled()
    // Finished with done, then stopped before the gates: it waits to be checked on resume, and the run
    // waits with it instead of calling itself done.
    expect(w.task.state).toBe('interrupted')
    expect(w.run.state).toBe('interrupted')
    expect(gated).toEqual([])
  })

  it('Take over drains the turn, then hands the model over while the run still holds the workspace', async () => {
    const { w, api, seen } = world()
    turn.script = (_req, controller) => untilAborted(controller)
    await start(api)
    await vi.waitFor(() => expect(host.driverOf('chat-1')).not.toBeNull())
    expect(await host.takeOver('chat-1')).toBe(true)
    // Resolved only once the model is the person's: the attempt has ended, the task is taken over.
    expect(w.task.state).toBe('taken_over')
    expect(w.handedOver).toEqual([`${w.binding?.database}:chat-1`])
    expect(host.driverOf('chat-1')).toBeNull()
    await settled()
    const order = seen.map((s) => s.path)
    const at = (path: string): number => order.indexOf(path)
    expect(at('/api/v1/orchestration/attempts/a-1/end')).toBeLessThan(
      at('/api/v1/orchestration/tasks/t-1/take-over')
    )
    expect(at('/api/v1/orchestration/tasks/t-1/take-over')).toBeLessThan(at('/api/v1/reservation/hand-over'))
    expect(at('/api/v1/reservation/hand-over')).toBeLessThan(at('/api/v1/reservation/release'))
    expect(w.run.state).toBe('done')
  })

  it('switching the mode off stops the run in its turn and gives the workspace back', async () => {
    const { w, api } = world()
    turn.script = (_req, controller) => untilAborted(controller)
    await start(api)
    await vi.waitFor(() => expect(turn.calls).toHaveLength(1))
    settings.orchestrationEnabled = false
    orchestrationSwitched(false)
    await settled()
    expect(w.run.state).toBe('interrupted')
    expect(w.run.note).toBe(OFF)
    expect(w.task.state).toBe('interrupted')
    expect(w.held).toBeNull()
  })

  it('a Stop before the turn began leaves no attempt behind: the task waits for the resume', async () => {
    const { w, api, seen } = world()
    // The skills are read last before the attempt is recorded; a Stop that lands meanwhile has no turn
    // to abort yet.
    await start(api, {
      getSkills: async () => {
        void stopRun('run-1')
        return []
      }
    })
    await settled()
    expect(turn.calls).toHaveLength(0)
    expect(w.task.attempts).toBe(0)
    expect(seen.some((s) => s.path.endsWith('/t-1/attempts'))).toBe(false)
    expect(w.task.state).toBe('interrupted')
    expect(w.run.state).toBe('interrupted')
    expect(w.run.note).toBe('Stopped by you.')
    expect(w.held).toBeNull()
  })

  it('the profile’s models stay those of the run’s provider when Settings switches to another', async () => {
    const { api } = world()
    turn.script = async (_req, _c, ctx) => {
      await finish(ctx)
      return answered()
    }
    await start(api, {
      getSkills: async () => {
        provider.chosen = 'openai'
        return []
      }
    })
    await settled()
    expect(turn.calls[0].req.reviewModel).toBe('anthropic/reviewer')
  })

  it('a task that fails stops the run there, with the reason, and asks for no next product', async () => {
    const { w, api, seen } = world()
    w.failBriefing = true
    await start(api)
    await settled()
    expect(w.task.state).toBe('interrupted')
    expect(w.run.state).toBe('interrupted')
    expect(w.run.note).toContain('The briefing could not be read.')
    expect(w.run.rule).toBe('error')
    expect(seen.filter((s) => s.path.endsWith('/run-1/next'))).toHaveLength(1)
    expect(turn.calls).toHaveLength(0)
    expect(w.held).toBeNull()
  })

  it('counts as working from its first check on: a research or a second run asked meanwhile waits', async () => {
    const { api } = world()
    turn.script = async (_req, _c, ctx) => {
      await finish(ctx)
      return answered()
    }
    const first = start(api)
    expect(batchRunning()).toBe(true)
    expect(await start(api)).toBe('A batch run is starting in this workspace. Wait a moment.')
    expect(await first).toBeNull()
    await settled()
    expect(batchRunning()).toBe(false)
  })

  it('does not start while a literature research of the Results tab works, and asks the backend nothing', async () => {
    const { api, seen } = world()
    let end!: () => void
    const research = outsideRun(() => new Promise<void>((r) => (end = r)))
    expect(await start(api)).toMatch(/literature research is still working/)
    expect(seen).toEqual([])
    end()
    await research
  })

  it('does not start while the mode is off, and asks the backend nothing', async () => {
    const { api, seen } = world()
    settings.orchestrationEnabled = false
    expect(await start(api)).toBe(OFF)
    expect(seen).toEqual([])
  })
})
