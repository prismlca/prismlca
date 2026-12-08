import { describe, expect, it } from 'vitest'

import { workRecompute } from './recomputeWork'
import type { TaskRecord } from './runRecords'
import type { TaskEnv } from './taskWork'
import { fakeBackend } from './test/fakeBackend'

/**
 * An outdated model given back to review without a run: the backend says whether it still goes and against which
 * profile; the gates that need no worker check it, the profile's gate among them; it is never written to; the end
 * goes back to the backend with the report and, when every gate held, the signals measured on the way.
 */

const task: TaskRecord = {
  id: 't-1',
  run_id: 'run-1',
  product_id: 'p-1',
  product_name: 'Shampoo Mild',
  state: 'provisioning',
  result: null,
  attempts: 0,
  lease: 4,
  chat_id: null,
  database: 'm-mild',
  binding_state: 'stale',
  cost_usd: 0,
  note: null,
  strategy: 'recompute'
}

const T = '/api/v1/orchestration/tasks/t-1/back-to-review'
const PROFILE = {
  methods: [
    ['test', 'gwp'],
    ['test', 'water']
  ],
  boundary: 'cradle-to-grave',
  done: { health_errors: 0 }
}

function world(over: Record<string, (body: any, path: string) => unknown> = {}) {
  let settled: any = null
  const { api, seen } = fakeBackend({
    [`POST ${T}/begin`]: () => ({ done: false, model: 'm-mild', profile: PROFILE }),
    [`POST ${T}/settle`]: (body) => {
      settled = body
      return { outcome: 'returned' }
    },
    'POST /api/v1/orchestration/tasks/t-1/move': () => ({ moved: true }),
    'GET /api/v1/orchestration/tasks/t-1/assumptions': () => ({ assumptions: [] }),
    'GET /api/v1/model/health/': () => ({ summary: { error: 0, warning: 1 } }),
    'GET /api/v1/model/reference/': () => ({
      candidates: [{ code: 'fill', name: 'filling', unit: 'unit', is_root: true }]
    }),
    'POST /api/v1/calc/lcia': (body) => ({
      results: body.methods.map((m: string[], i: number) => ({ method: m, score: 0.5 + i, unit: 'kg' }))
    }),
    'GET /api/v1/study': () => ({ functional_unit: '1 bottle', system_boundaries: 'Cradle-to-grave' }),
    'GET /api/v1/model/graph/': () => ({ nodes: [], edges: [], bg_nodes: [], bg_edges: [] }),
    'GET /api/v1/databases': () => [],
    'GET /api/v1/provenance/review/': () => null,
    ...over
  })
  return { api, seen, settled: () => settled }
}

function env(api: TaskEnv['api'], halted: () => boolean = () => false): TaskEnv {
  return {
    api,
    token: 'tok',
    halted,
    inHand: () => undefined,
    step: () => undefined
  } as unknown as TaskEnv
}

describe('a model given back to review without a run', () => {
  it('passes the gates a model can pass without a worker and settles with what was measured', async () => {
    const w = world()
    await workRecompute(env(w.api), task)
    const report = w.settled().report
    expect(report.passed).toBe(true)
    expect(report.gates.map((g: { gate: string }) => g.gate)).toEqual([
      'reference',
      'computed',
      'health',
      'profile'
    ])
    expect(w.settled().signals.results.map((r: { method: string[] }) => r.method)).toEqual(PROFILE.methods)
    expect(w.settled().signals.lead).toEqual(['test', 'gwp'])
    // Nothing is written into the model: every write the core takes goes elsewhere.
    expect(w.seen.filter((s) => s.method === 'POST' && s.path.startsWith('/api/v1/model/'))).toEqual([])
  })

  it('settles a failed gate without signals, for the model to stay outdated', async () => {
    const w = world({
      'GET /api/v1/model/health/': () => ({ summary: { error: 2, warning: 0 }, findings: [] })
    })
    await workRecompute(env(w.api), task)
    expect(w.settled().report.passed).toBe(false)
    expect(w.settled().report.first).toMatch(/^health: check_model_health finds 2 error/)
    expect(w.settled().signals).toBeUndefined()
  })

  it('ends at once when the backend says the model no longer goes back', async () => {
    const w = world({
      [`POST ${T}/begin`]: () => ({ done: true, outcome: 'skipped', note: 'Needs a new run.' })
    })
    await workRecompute(env(w.api), task)
    expect(w.settled()).toBeNull()
    expect(w.seen.some((s) => s.path.startsWith('/api/v1/calc'))).toBe(false)
  })

  it('waits as interrupted when the run stops while it checks', async () => {
    const w = world()
    await workRecompute(
      env(w.api, () => true),
      task
    )
    expect(w.settled()).toBeNull()
    const move = w.seen.find((s) => s.path.endsWith('/move'))
    expect((move?.body as { to: string }).to).toBe('interrupted')
  })
})
