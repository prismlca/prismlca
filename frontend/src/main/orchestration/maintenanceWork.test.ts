import { describe, expect, it } from 'vitest'

import { workPlan } from './maintenanceWork'
import type { TaskRecord } from './runRecords'
import type { TaskEnv } from './taskWork'
import { fakeBackend, Refusal, type Seen } from './test/fakeBackend'

/**
 * A work order's target carried out without an AI worker: each step looked at before it is written, written
 * under its own operation id, closed with what happened; a conflict stops the target; a stop between two
 * steps leaves the rest for later; then the gates and the target's end.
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
  binding_state: 'accepted',
  cost_usd: 0,
  note: null,
  strategy: 'apply_plan'
}

const ops = [
  {
    id: 'op-a',
    seq: 0,
    step: 0,
    kind: 'replace_supplier',
    process: 'fill',
    uid: 'fill-1',
    before: { input: ['bg', 'elec-de'] },
    after: { input: ['bg', 'elec-fr'] },
    state: 'planned',
    outcome: null
  },
  {
    id: 'op-b',
    seq: 1,
    step: 1,
    kind: 'set_parameter',
    name: 'a',
    before: { amount: 1, formula: null },
    after: { amount: 2 },
    state: 'planned',
    outcome: null
  }
]

const T = '/api/v1/orchestration/tasks/t-1/maintenance'

function world(
  states: Record<string, string[]>,
  over: Record<string, (body: any, path: string) => unknown> = {}
) {
  const asked: Record<string, number> = {}
  const closed: Array<{ op: string; outcome: string; note?: string }> = []
  let settled: any = null
  const { api, seen } = fakeBackend({
    [`POST ${T}/begin`]: () => ({ done: false, model: 'm-mild', birth: 'b', backup_id: 'bk-1', ops }),
    [`GET ${T}/ops/`]: (_b, path) => {
      const op = path.split('/ops/')[1].split('/')[0]
      const n = (asked[op] = (asked[op] ?? 0) + 1)
      const list = states[op] ?? ['before']
      return { id: op, state: list[Math.min(n, list.length) - 1], now: null }
    },
    [`POST ${T}/ops/`]: (body, path) => {
      closed.push({ op: path.split('/ops/')[1].split('/')[0], outcome: body.outcome, note: body.note })
      return {}
    },
    [`POST ${T}/settle`]: (body) => {
      settled = body
      return { outcome: 'changed', binding_state: 'needs_review' }
    },
    'GET /api/v1/orchestration/tasks/t-1/briefing': () => ({
      profile: { rev: 1, body: { methods: [['test', 'gwp']], done: { health_errors: 0 } } }
    }),
    'POST /api/v1/orchestration/tasks/t-1/move': () => ({ moved: true }),
    'GET /api/v1/model/health/': () => ({ summary: { error: 0, warning: 1 } }),
    'GET /api/v1/model/reference/': () => ({
      candidates: [{ code: 'fill', name: 'filling', unit: 'unit', is_root: true }]
    }),
    'POST /api/v1/calc/lcia': () => ({ results: [{ method: ['test', 'gwp'], score: 0.5, unit: 'kg' }] }),
    'POST /api/v1/model/exchanges/input': () => ({}),
    'POST /api/v1/params': () => ({}),
    ...over
  })
  return { api, seen, closed, settled: () => settled }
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

const writes = (seen: Seen[]): Seen[] =>
  seen.filter((s) => s.method === 'POST' && !s.path.includes('orchestration'))

describe('a plan carried out step by step', () => {
  it('writes a step that holds the value the dry run read, under its own id, and closes one already done', async () => {
    const w = world({ 'op-a': ['before', 'after'], 'op-b': ['after'] })
    await workPlan(env(w.api), task)
    const written = writes(w.seen).filter((s) => !s.path.includes('/calc/'))
    expect(written.map((s) => [s.path, s.headers?.['X-Prism-Turn']])).toEqual([
      ['/api/v1/model/exchanges/input', 'op-a']
    ])
    expect(written[0].body).toMatchObject({
      activity_database: 'm-mild',
      activity_code: 'fill',
      uid: 'fill-1',
      input_database: 'bg',
      input_code: 'elec-fr',
      source: 'ai'
    })
    expect(w.closed).toEqual([
      { op: 'op-a', outcome: 'applied', note: undefined },
      { op: 'op-b', outcome: 'already', note: undefined }
    ])
    expect(w.settled().report.passed).toBe(true)
    expect(w.settled().report.gates.map((g: { gate: string }) => g.gate)).toEqual([
      'reference',
      'computed',
      'health'
    ])
    expect(w.settled().signals.results).toEqual([{ method: ['test', 'gwp'], score: 0.5, unit: 'kg' }])
  })

  it('publishes the assumptions still in the model and its last review findings, not empty signals', async () => {
    const w = world(
      { 'op-a': ['before', 'after'], 'op-b': ['after'] },
      {
        'GET /api/v1/orchestration/tasks/t-1/assumptions': () => ({
          assumptions: [
            {
              id: 'A-0000a1',
              attempt_id: 'x',
              target: { kind: 'parameter', database: 'm-mild', name: 'a' },
              statement: 'fill mass',
              body: {},
              state: 'rendered'
            }
          ]
        }),
        'GET /api/v1/model/graph/': () => ({ nodes: [], edges: [] }),
        'GET /api/v1/params': () => [{ name: 'a', description: '[A-0000a1] fill mass' }],
        'POST /api/v1/calc/sensitivity/tornado': () => ({
          baseline: [0.5],
          entries: [{ param: 'a', base: 1, low_value: 0.9, high_value: 1.1, low: [0.45], high: [0.55] }]
        }),
        'GET /api/v1/provenance/review/': () => ({
          findings: [
            { id: 'F1', finding: 'water share unsourced', resolution: 'open', reason: null },
            { id: 'F2', finding: 'old', resolution: 'fixed', reason: null }
          ]
        })
      }
    )
    await workPlan(env(w.api), task)
    const signals = w.settled().signals
    expect(signals.assumptions).toEqual([
      { id: 'A-0000a1', share: expect.closeTo(1), share_basis: 'sensitivity' }
    ])
    expect(signals.review).toEqual({
      findings: 2,
      open: [{ id: 'F1', finding: 'water share unsourced', grade: null }]
    })
  })

  it('stops at a conflict: nothing after it is looked at, and the target ends without gates', async () => {
    const w = world({ 'op-a': ['other'] })
    await workPlan(env(w.api), task)
    expect(writes(w.seen)).toEqual([])
    expect(w.closed.map((c) => [c.op, c.outcome])).toEqual([['op-a', 'conflict']])
    expect(w.closed[0].note).toContain('neither what the dry run read')
    expect(w.settled().report).toEqual({ passed: false, first: 'A step was not carried out.', gates: [] })
  })

  it('a write refused but found done afterwards (its answer lost) counts as applied', async () => {
    const w = world(
      { 'op-a': ['before', 'after'], 'op-b': ['before', 'before'] },
      {
        'POST /api/v1/model/exchanges/input': () => {
          throw new Refusal(500, 'connection reset')
        },
        'POST /api/v1/params': () => {
          throw new Refusal(409, 'parameter is locked')
        }
      }
    )
    await workPlan(env(w.api), task)
    expect(w.closed.map((c) => [c.op, c.outcome, c.note])).toEqual([
      ['op-a', 'applied', undefined],
      ['op-b', 'failed', 'parameter is locked']
    ])
    expect(w.settled().report.passed).toBe(false)
  })

  it('a write answered but not holding fails its step; a plain parameter value detaches its formula', async () => {
    const w = world({ 'op-a': ['before', 'after'], 'op-b': ['before', 'before'] })
    await workPlan(env(w.api), task)
    const param = writes(w.seen).find((s) => s.path === '/api/v1/params')
    expect(param?.body).toMatchObject({ database: 'm-mild', name: 'a', amount: 2, formula: '' })
    expect(w.closed.map((c) => [c.op, c.outcome])).toEqual([
      ['op-a', 'applied'],
      ['op-b', 'failed']
    ])
    expect(w.closed[1].note).toContain('The step was written, but the model holds')
    expect(w.settled().report.passed).toBe(false)
  })

  it('a stop between two steps leaves the task interrupted and the rest of the journal open', async () => {
    let n = 0
    const w = world({ 'op-a': ['before', 'after'] })
    await workPlan(
      env(w.api, () => ++n > 1),
      task
    )
    expect(w.closed.map((c) => c.op)).toEqual(['op-a'])
    expect(
      w.seen.some((s) => s.path.endsWith('/move') && (s.body as { to: string }).to === 'interrupted')
    ).toBe(true)
    expect(w.settled()).toBeNull()
  })

  it('a target with nothing to do ends at begin', async () => {
    const w = world({}, { [`POST ${T}/begin`]: () => ({ done: true, outcome: 'unchanged' }) })
    await workPlan(env(w.api), task)
    expect(w.seen.map((s) => s.path)).toEqual([`${T}/begin`])
  })
})
