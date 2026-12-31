/**
 * A scripted backend for batch runs over several products at once: the orchestration routes keep the
 * records the way the backend does (orchestration/runs.py, ledger.py) — leases, the queue, live ledger
 * bookings, attempts the provider cut off not counted, a run that waits while a product stopped on its
 * own waits — and the core routes provide models and chats. Enough to watch a pool of workers, not a
 * second backend: the rules themselves are tested against the real one in backend/tests.
 */
import { fakeBackend } from './fakeBackend'

const O = '/api/v1/orchestration'
const ACTIVE = ['provisioning', 'running', 'gating', 'publishing']

export interface PoolTask {
  id: string
  name: string
  state: string
  lease: number
  chat_id: string | null
  cost: number
  binding: { database: string; birth: string; state: string } | null
  /** Attempt ids in order. */
  attempts: string[]
}

export interface PoolWorld {
  run: { state: string; note?: string; rule?: string; spent: number }
  tasks: PoolTask[]
  attempts: Record<string, { task: string; outcome?: string; finish?: string; booked: number }>
  held: string | null
  handedOver: string[]
  /** What `GET /runs/{id}/health` says should pause the run. */
  healthPause: { rule: string; key: string; note: string } | null
}

export interface PoolOptions {
  products: number
  workers?: number
  budget?: number
  cap?: number
  dearest?: number
  /** The first product has a saved photo. */
  photo?: boolean
}

export function poolWorld(o: PoolOptions) {
  const w: PoolWorld = {
    run: { state: 'running', spent: 0 },
    tasks: Array.from({ length: o.products }, (_, i) => ({
      id: `t-${i + 1}`,
      name: `P${i + 1}`,
      state: 'queued',
      lease: 0,
      chat_id: null,
      cost: 0,
      binding: null,
      attempts: []
    })),
    attempts: {},
    held: null,
    handedOver: [],
    healthPause: null
  }
  const models: Record<string, string> = {}
  const cap = o.cap ?? 4
  const task = (id: string): PoolTask => {
    const t = w.tasks.find((x) => x.id === id)
    if (!t) throw new Error(`no task ${id}`)
    return t
  }
  const record = (t: PoolTask) => ({
    id: t.id,
    run_id: 'run-1',
    product_id: `p-${t.id}`,
    product_name: t.name,
    state: t.state,
    result: null,
    attempts: tries(t),
    lease: t.lease,
    chat_id: t.chat_id,
    database: t.binding?.database ?? null,
    binding_state: t.binding?.state ?? null,
    cost_usd: t.cost,
    note: null
  })
  /** Attempts that count: one the provider cut off, or a stop before it ran, is not the worker's. */
  const tries = (t: PoolTask): number =>
    t.attempts.filter((a) => !['provider', 'cancelled'].includes(w.attempts[a].outcome ?? '')).length
  const taskOf = (path: string): PoolTask => task(path.split('/')[5])
  const briefing = (t: PoolTask) => ({
    run: { id: 'run-1', title: 'Build models', settings: {} },
    task: { id: t.id, attempts: tries(t), chat_id: t.chat_id },
    product: {
      id: `p-${t.id}`,
      key: t.name,
      revision: 'r',
      fields: { name: t.name },
      provenance: {},
      photo: !!o.photo && t.id === 't-1'
    },
    profile: {
      rev: 1,
      body: { background: { database: 'bg' }, methods: [['m']], cost_cap_per_product_usd: { pilot: cap } }
    },
    rules: { rev: 0, rules: [], skills: [] },
    family: { key: null, path: [] },
    knowledge: [],
    previous_attempt: null
  })

  const backend = fakeBackend({
    'POST /api/v1/reservation/acquire': () => ({ token: (w.held = 'tok') }),
    'POST /api/v1/reservation/release': () => ({ released: !(w.held = null) }),
    'POST /api/v1/reservation/chats': () => ({ ok: true }),
    'POST /api/v1/reservation/hand-over': (b) => {
      w.handedOver.push(b.database)
      return { ok: true }
    },
    [`GET ${O}/runs/run-1/health`]: () => ({ pause: w.healthPause }),
    [`GET ${O}/runs/run-1`]: () => ({
      id: 'run-1',
      title: 'Build models',
      state: w.run.state,
      spent_usd: w.run.spent,
      pause_rule: w.run.rule ?? null,
      limits: { workers: o.workers ?? 4, budget_usd: o.budget ?? 0, cap_usd: cap },
      dearest_request_usd: o.dearest ?? 0,
      tasks: w.tasks.map(record)
    }),
    [`POST ${O}/runs/run-1/next`]: () => {
      if (w.run.state !== 'running') return { task: null }
      const t = w.tasks.find((x) => x.state === 'queued')
      if (!t) {
        if (w.tasks.some((x) => ACTIVE.includes(x.state))) return { task: null }
        const waiting = w.tasks.some((x) => x.state === 'interrupted')
        w.run.state = waiting ? 'interrupted' : 'done'
        if (waiting) w.run.rule = 'user'
        return { task: null }
      }
      t.state = 'provisioning'
      t.lease += 1
      return { task: record(t) }
    },
    [`POST ${O}/runs/run-1/state`]: (b) => {
      if (w.run.state === b.to) {
        // Cancelled again: what the products in hand left waiting goes with the rest.
        if (b.to === 'cancelled')
          for (const t of w.tasks)
            if (['queued', 'interrupted', 'waiting_for_decision'].includes(t.state)) t.state = 'cancelled'
        return { id: 'run-1', state: b.to }
      }
      w.run.state = b.to
      w.run.note = b.note
      w.run.rule = b.to === 'interrupted' ? (b.rule ?? 'user') : undefined
      for (const t of w.tasks) {
        if (b.to === 'interrupted' && t.state === 'queued') t.state = 'interrupted'
        if (b.to === 'running' && t.state === 'interrupted') t.state = 'queued'
        if (b.to === 'cancelled' && ['queued', 'interrupted', 'waiting_for_decision'].includes(t.state))
          t.state = 'cancelled'
      }
      return { id: 'run-1', state: b.to }
    },
    [`GET ${O}/products/p-t-1/photo`]: () => ({ data_b64: '/9j/', current: true }),
    [`GET ${O}/tasks/`]: (_b, path) => {
      const t = taskOf(path)
      if (path.endsWith('/briefing')) return briefing(t)
      if (path.endsWith('/binding')) return { binding: t.binding }
      if (path.endsWith('/assumptions')) return { assumptions: [] }
      return { ...record(t), decisions: [] }
    },
    [`POST ${O}/tasks/`]: (b, path) => {
      const t = taskOf(path)
      const action = path.split('/')[6]
      if (action === 'start') return { strategy: 'new', reason: 'A pilot is built from its data alone.' }
      if (action === 'operations')
        return { id: `op-${t.id}`, target: b.target, state: 'planned', resumed: false }
      if (action === 'bind') {
        t.binding = { database: b.database, birth: b.birth, state: 'incomplete' }
        return { id: `b-${t.id}`, created: true }
      }
      if (action === 'attempts') {
        const id = `${t.id}-a${t.attempts.length + 1}`
        t.attempts.push(id)
        w.attempts[id] = { task: t.id, booked: 0 }
        t.state = 'running'
        t.chat_id = b.chat_id
        return { id, n: t.attempts.length, turn_id: b.turn_id }
      }
      if (action === 'after-turn') {
        const a = w.attempts[b.attempt_id]
        t.state = a.finish === 'done' ? 'gating' : tries(t) >= 3 ? 'needs_attention' : 'queued'
        return { state: t.state, moved: true }
      }
      if (action === 'move') {
        const moved = b.lease === t.lease && b.expect.includes(t.state)
        if (moved) t.state = b.to
        return { moved }
      }
      if (action === 'publish') {
        t.state = 'finished'
        t.binding!.state = 'needs_review'
        return { binding_state: 'needs_review', changed: [] }
      }
      if (action === 'retry') {
        t.state = w.run.state === 'running' ? 'queued' : 'interrupted'
        t.lease += 1
        return record(t)
      }
      if (action === 'take-over') {
        if (!['finished', 'taken_over', 'cancelled'].includes(t.state)) {
          t.state = 'taken_over'
          t.lease += 1
        }
        return record(t)
      }
      throw new Error(`no task route ${path}`)
    },
    [`POST ${O}/operations/`]: () => ({ closed: true }),
    [`POST ${O}/attempts/`]: (b, path) => {
      const id = path.split('/')[5]
      const a = w.attempts[id]
      const t = task(a.task)
      if (path.endsWith('/finish')) {
        a.finish ??= b.status
        return { recorded: true, status: b.status }
      }
      if (path.endsWith('/ledger')) {
        if (!a.outcome) {
          a.booked += b.cost_usd
          t.cost += b.cost_usd
          w.run.spent += b.cost_usd
        }
        return { booked: true, spent_usd: w.run.spent }
      }
      a.outcome = b.outcome
      const more = Math.max(0, b.cost_usd - a.booked)
      t.cost += more
      w.run.spent += more
      return { ended: true, finish_status: a.finish ?? null }
    },
    'GET /api/v1/databases/born/': (_b, path) => ({ database: models[path.split('/').pop()!] ?? null }),
    'GET /api/v1/databases': () => Object.values(models).map((name) => ({ name, kind: 'foreground' })),
    'GET /api/v1/orchestration/model-names': () => ({ names: Object.values(models) }),
    'POST /api/v1/databases/foreground': (b) => {
      models[b.birth] = b.name
      return {}
    },
    'POST /api/v1/study': () => ({}),
    'POST /api/v1/ai/chats/': (_b, path) => ({ id: `chat-${decodeURIComponent(path.split('/').pop()!)}` }),
    'GET /api/v1/ai/chats/': () => ({ messages: [] })
  })
  /** The chat a product's worker drives, once its model exists. */
  const chatOf = (name: string): string => `chat-${task(`t-${name.slice(1)}`).binding?.database ?? name}`
  return { w, task, chatOf, ...backend }
}
