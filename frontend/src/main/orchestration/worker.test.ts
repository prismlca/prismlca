import { describe, expect, it, vi } from 'vitest'

import { assumptionBlock, checkAssumptions, markersIn, mergeBlock } from './assumptions'
import { briefingText } from './briefing'
import { runGates } from './gates'
import { LOCKED_WAITS_MS, modelName, provision, studyPrefill } from './provision'
import type { Assumption, Briefing, TaskRecord } from './runRecords'
import { fakeBackend, Refusal } from './test/fakeBackend'
import { orchestrationTool } from './tool'
import { validateToolArgs } from '../ai/argSchema'
import type { ToolCtx } from '../ai/tools'

/**
 * The batch worker's parts on their own: an assumption's block in a comment, the gates, providing the
 * model (and finding it again after an interruption), the briefing, and the `orchestration` tool.
 */

const profile = {
  purpose: 'Footprints of a retail range',
  background: { database: 'ecoinvent-3.12' },
  methods: [['EF v3.1', 'climate change', 'GWP100']],
  functional_unit: { primary: '1 piece as sold', secondary: 'per kg' },
  boundary: 'cradle-to-grave',
  stages: ['raw materials', 'packaging'],
  country_of_sale: 'DE',
  done: { health_errors: 0, review: 'required' }
}

const briefing = (over: Partial<Briefing> = {}): Briefing => ({
  run: { id: 'run-1', title: 'Build models', settings: {} },
  task: { id: 't-1', attempts: 0, chat_id: null },
  product: {
    id: 'p-1',
    key: 'A-100',
    revision: 'rev-1',
    fields: { name: 'Shampoo 250 ml', mass_net: { value: 250, unit: 'ml' } },
    provenance: { mass_net: 'column F' }
  },
  profile: { rev: 2, body: profile },
  rules: {
    rev: 1,
    rules: [{ id: 'R1', text: 'Use market datasets.' }],
    skills: [{ id: 's-1', name: 'Packaging', content: 'PACKAGING-SKILL-TEXT' }]
  },
  family: { key: 'shampoo', path: ['Personal care', 'Shampoo'] },
  knowledge: [],
  previous_attempt: null,
  ...over
})

const task: TaskRecord = {
  id: 't-1',
  run_id: 'run-1',
  product_id: 'p-1',
  product_name: 'Shampoo 250 ml',
  state: 'provisioning',
  result: null,
  attempts: 0,
  lease: 3,
  chat_id: null,
  database: null,
  binding_state: null,
  cost_usd: 0,
  note: null
}

describe('an assumption in a comment', () => {
  it('keeps every line that is not its block, and replaces its own block in place', () => {
    const block = assumptionBlock('A-1a2b3c', {
      statement: 'Cap is PP',
      value: 3,
      unit: 'g',
      basis: 'similar bottles'
    })
    expect(block).toBe('[A-1a2b3c] Cap is PP. Value: 3 g. Basis: similar bottles.')
    // A basis that ends its own sentence keeps one full stop.
    expect(assumptionBlock('A-1a2b3c', { statement: 'Cap is PP.', basis: 'Web research off.' })).toBe(
      '[A-1a2b3c] Cap is PP. Basis: Web research off.'
    )
    const once = mergeBlock('Measured by the supplier.', 'A-1a2b3c', block)
    expect(once).toBe(`Measured by the supplier.\n${block}`)
    const again = mergeBlock(once, 'A-1a2b3c', '[A-1a2b3c] Cap is PE Basis: label.')
    expect(again).toBe('Measured by the supplier.\n[A-1a2b3c] Cap is PE Basis: label.')
    expect(markersIn(again)).toEqual(['A-1a2b3c'])
  })
})

const row = (id: string, statement: string, code = 'bottle', exchange = 'u1'): Assumption => ({
  id,
  attempt_id: 'a-1',
  target: { kind: 'exchange', database: 'Shampoo', code, exchange },
  statement,
  body: {},
  state: 'rendered'
})

function modelBackend(comments: Record<string, string>, processComment = '', params: unknown[] = []) {
  return fakeBackend({
    'GET /api/v1/model/graph/': () => ({
      nodes: [{ code: 'bottle', name: 'Bottle' }],
      edges: [],
      bg_nodes: []
    }),
    'GET /api/v1/model/activity': () => ({
      activity: { comment: processComment },
      exchanges: Object.entries(comments).map(([uid, comment]) => ({ uid, comment }))
    }),
    'GET /api/v1/params': () => params
  })
}

describe('the assumptions gate', () => {
  it('passes when every assumption stands at its target', async () => {
    const { api } = modelBackend({ u1: 'x\n[A-aaaaaa] Cap is PP' })
    expect((await checkAssumptions(api, 'Shampoo', [row('A-aaaaaa', 'Cap is PP')])).ok).toBe(true)
  })

  it('fails on a block that was removed, and names what to do', async () => {
    const { api } = modelBackend({ u1: 'only the supplier’s note' })
    const r = await checkAssumptions(api, 'Shampoo', [row('A-aaaaaa', 'Cap is PP')])
    expect(r.ok).toBe(false)
    expect(r.detail).toContain('A-aaaaaa')
    expect(r.detail).toMatch(/assume/)
  })

  it('takes an assumption recorded again on a rebuilt exchange in place of the old one', async () => {
    const { api } = modelBackend({ u2: '[A-bbbbbb] Cap is PP' })
    const rows = [row('A-aaaaaa', 'Cap is PP', 'bottle', 'u1'), row('A-bbbbbb', 'Cap is PP', 'bottle', 'u2')]
    expect((await checkAssumptions(api, 'Shampoo', rows)).ok).toBe(true)
  })

  it('fails on one the copy came with while it stands as it was, or is gone without a word why', async () => {
    const came = (marker: string, state: string): Assumption => ({
      ...row(`A-${marker}`, `Came as ${marker}`),
      state,
      inherited_from: `A-${marker}`,
      marker: `A-${marker}`
    })
    const { api } = modelBackend({ u1: '[A-aaaaaa] Cap is PP\n[A-111111] Came as 111111' })
    const rows = [row('A-aaaaaa', 'Cap is PP'), came('111111', 'pending'), came('222222', 'pending')]
    const r = await checkAssumptions(api, 'Shampoo', rows)
    expect(r.ok).toBe(false)
    expect(r.detail).toMatch(/\[A-111111\] \(“Came as 111111”\) came with the copied model and still stand/)
    expect(r.detail).toMatch(
      /\[A-222222\] \(“Came as 222222”\) came with the copied model and are no longer in it/
    )
    // Settled ones (adapted or dropped) are not asked about again.
    const settled = [row('A-aaaaaa', 'Cap is PP'), came('222222', 'rendered')]
    expect((await checkAssumptions(api, 'Shampoo', settled)).ok).toBe(false) // [A-111111] stands, unexplained
    const { api: clean } = modelBackend({ u1: '[A-aaaaaa] Cap is PP' })
    expect((await checkAssumptions(clean, 'Shampoo', settled)).ok).toBe(true)
  })

  it('fails on a marker no assumption explains', async () => {
    const { api } = modelBackend({ u1: '[A-aaaaaa] Cap is PP' }, '[A-cccccc] hand-written')
    const r = await checkAssumptions(api, 'Shampoo', [row('A-aaaaaa', 'Cap is PP')])
    expect(r.ok).toBe(false)
    expect(r.detail).toContain('[A-cccccc]')
  })
})

function gateBackend(over: Record<string, (b: any, p: string) => unknown> = {}) {
  return fakeBackend({
    'GET /api/v1/model/reference/': () => ({
      candidates: [{ code: 'sold', name: 'Shampoo, sold', is_root: true }]
    }),
    'POST /api/v1/calc/lcia': () => ({ results: [{ method: profile.methods[0], score: 0.42 }] }),
    'GET /api/v1/model/health/': () => ({ summary: { error: 0, warning: 2 } }),
    'GET /api/v1/study': () => ({ functional_unit: '1 piece', system_boundaries: 'Cradle to grave' }),
    'GET /api/v1/model/graph/': () => ({
      nodes: [
        { code: 'sold', name: 'Shampoo, sold', tags: [{ dimension: 'Life-cycle phase', value: 'packaging' }] }
      ],
      edges: [],
      bg_nodes: [{ database: 'ecoinvent-3.12' }]
    }),
    'GET /api/v1/databases': () => [
      { name: 'ecoinvent-3.12', kind: 'background' },
      { name: 'Shampoo', kind: 'foreground' }
    ],
    'GET /api/v1/model/activity': () => ({ activity: { comment: '' }, exchanges: [] }),
    'GET /api/v1/params': () => [],
    'GET /api/v1/provenance/review/': () => ({
      review_id: 'r1',
      model_fingerprint: 'fp-now',
      fp_schema: 1,
      complete: true,
      gaps: [],
      partial: false,
      tagged: true,
      no_findings: false,
      findings: [{ id: 'F1', finding: 'x', resolution: 'fixed', reason: null }],
      unresolved: []
    }),
    // As the backend answers: the model's own hash apart from the combined one, which mixes in methods.
    'POST /api/v1/model/fingerprint': () => ({
      schema: 1,
      model: 'fp-now',
      methods: null,
      fingerprint: 'combined-fp'
    }),
    ...over
  })
}

const gate = (api: ReturnType<typeof gateBackend>['api']) =>
  runGates({ api, database: 'Shampoo', profile, finishStatus: 'done', assumptions: [] })

describe('the gates', () => {
  it('pass a model that holds every check', async () => {
    const r = await gate(gateBackend().api)
    expect(r.gates.map((g) => [g.gate, g.ok])).toEqual([
      ['finished', true],
      ['reference', true],
      ['computed', true],
      ['health', true],
      ['profile', true],
      ['assumptions_in_model', true],
      ['review', true]
    ])
    expect(r.passed).toBe(true)
  })

  it('refuse two reference processes, and name them', async () => {
    const { api } = gateBackend({
      'GET /api/v1/model/reference/': () => ({
        candidates: [
          { code: 'a', name: 'A', is_root: true },
          { code: 'b', name: 'B', is_root: true }
        ]
      })
    })
    const r = await gate(api)
    expect(r.passed).toBe(false)
    expect(r.first).toMatch(/^reference: 2 processes/)
    expect(r.gates.find((g) => g.gate === 'computed')?.ok).toBe(false)
  })

  it('count a method without a finite result as not calculated', async () => {
    const { api } = gateBackend({
      'POST /api/v1/calc/lcia': () => ({ results: [{ method: profile.methods[0], score: null }] })
    })
    expect((await gate(api)).first).toMatch(/^computed: No finite result/)
  })

  it('refuse a review of an earlier state, or one whose findings are open', async () => {
    const changed = gateBackend({
      'POST /api/v1/model/fingerprint': () => ({ schema: 1, model: 'fp-later', fingerprint: 'combined' })
    })
    expect((await gate(changed.api)).first).toMatch(
      /^review: The model was edited after the last review; a review_model call with "resolutions" only records/
    )
    const older = gateBackend({
      'POST /api/v1/model/fingerprint': () => ({ schema: 2, model: 'fp-now', fingerprint: 'combined' })
    })
    expect((await gate(older.api)).first).toMatch(/^review: The last review_model was recorded by an earlier/)
    const open = gateBackend({
      'GET /api/v1/provenance/review/': () => ({
        review_id: 'r1',
        model_fingerprint: 'fp-now',
        fp_schema: 1,
        complete: true,
        gaps: [],
        partial: false,
        tagged: true,
        no_findings: false,
        findings: [{ id: 'F2', finding: 'y', resolution: null, reason: null }],
        unresolved: ['F2']
      })
    })
    expect((await gate(open.api)).first).toMatch(/^review: Findings F2/)
    const none = gateBackend({ 'GET /api/v1/provenance/review/': () => null })
    expect((await gate(none.api)).first).toBe('review: review_model has not run on this model.')
  })

  it('refuse a stage tag outside the profile and an input from another background', async () => {
    const { api } = gateBackend({
      'GET /api/v1/model/graph/': () => ({
        nodes: [{ code: 'sold', tags: [{ dimension: 'stage', value: 'Transport' }] }],
        edges: [],
        bg_nodes: [{ database: 'ecoinvent-3.12' }, { database: 'other-bg' }]
      }),
      'GET /api/v1/databases': () => [
        { name: 'ecoinvent-3.12', kind: 'background' },
        { name: 'other-bg', kind: 'background' }
      ]
    })
    const r = await gate(api)
    expect(r.first).toMatch(/^profile: Inputs come from other-bg/)
    expect(r.first).toContain('Transport')
  })
})

describe('providing the model', () => {
  it('journals the step, creates the model under its birth id and the step’s turn, and binds it', async () => {
    const { api, seen } = fakeBackend({
      'GET /api/v1/orchestration/tasks/t-1/binding': () => ({ binding: null }),
      'POST /api/v1/orchestration/tasks/t-1/operations': (b) => ({
        id: 'op-1',
        target: b.target,
        state: 'planned',
        resumed: false
      }),
      'GET /api/v1/databases': () => [{ name: 'Shampoo 250 ml', kind: 'foreground' }],
      'GET /api/v1/orchestration/model-names': () => ({ names: ['Shampoo 250 ml'] }),
      'GET /api/v1/databases/born/': () => ({ database: null }),
      'POST /api/v1/databases/foreground': () => ({}),
      'POST /api/v1/study': () => ({}),
      'POST /api/v1/orchestration/tasks/t-1/bind': () => ({ id: 'b-1', created: true }),
      'POST /api/v1/orchestration/operations/op-1/close': () => ({ closed: true })
    })
    expect(await provision(api, task, briefing())).toEqual({ database: 'Shampoo 250 ml (2)' })
    const create = seen.find((s) => s.path === '/api/v1/databases/foreground')!
    const plan = seen.find((s) => s.path.endsWith('/operations'))!
    expect((create.body as any).birth).toBe((plan.body as any).target.birth)
    expect(create.headers?.['X-Prism-Turn']).toBe('op-1')
    expect(seen.find((s) => s.path === '/api/v1/study')?.body).toMatchObject({
      database: 'Shampoo 250 ml (2)',
      goal: profile.purpose,
      system_boundaries: 'cradle-to-grave'
    })
    expect(seen.map((s) => s.path).indexOf('/api/v1/databases/foreground')).toBeLessThan(
      seen.map((s) => s.path).indexOf('/api/v1/orchestration/tasks/t-1/bind')
    )
  })

  it('files the model it created in the portfolio’s folder before binding it, and leaves a bound one alone', async () => {
    const filed: string[] = []
    const routes = (bound: boolean) =>
      fakeBackend({
        'GET /api/v1/orchestration/tasks/t-1/binding': () =>
          bound ? { binding: { database: 'Shampoo', birth: 'orc-abc' } } : { binding: null },
        'POST /api/v1/orchestration/tasks/t-1/operations': (b) => ({
          id: 'op-1',
          target: b.target,
          state: 'planned',
          resumed: false
        }),
        'GET /api/v1/orchestration/model-names': () => ({ names: [] }),
        'GET /api/v1/databases/born/': () => ({ database: bound ? 'Shampoo' : null }),
        'POST /api/v1/databases/foreground': () => ({}),
        'POST /api/v1/study': () => ({}),
        'POST /api/v1/orchestration/portfolios/pf-1/folder/file': (b) => {
          filed.push(`${b.database} for ${b.product_id}`)
          return { folder_id: 'f-1' }
        },
        'POST /api/v1/orchestration/tasks/t-1/bind': () => ({ id: 'b-1', created: true }),
        'POST /api/v1/orchestration/operations/op-1/close': () => ({ closed: true })
      })
    const inPortfolio = briefing({
      run: { id: 'run-1', title: 'Build models', settings: {}, portfolio_id: 'pf-1' }
    })

    const fresh = routes(false)
    expect(await provision(fresh.api, task, inPortfolio)).toEqual({ database: 'Shampoo 250 ml' })
    expect(filed).toEqual(['Shampoo 250 ml for p-1'])
    const paths = fresh.seen.map((s) => s.path)
    expect(paths.indexOf('/api/v1/orchestration/portfolios/pf-1/folder/file')).toBeLessThan(
      paths.indexOf('/api/v1/orchestration/tasks/t-1/bind')
    )

    // Bound before: wherever a person has put the model since, it stays there.
    filed.length = 0
    const again = routes(true)
    expect(await provision(again.api, task, inPortfolio)).toEqual({ database: 'Shampoo' })
    expect(filed).toEqual([])
  })

  it('after an interruption, finds the model it already created instead of creating another', async () => {
    const { api, seen } = fakeBackend({
      'GET /api/v1/orchestration/tasks/t-1/binding': () => ({ binding: null }),
      'POST /api/v1/orchestration/tasks/t-1/operations': () => ({
        id: 'op-1',
        target: { name: 'Shampoo 250 ml', birth: 'orc-abc' },
        state: 'planned',
        resumed: true
      }),
      'GET /api/v1/databases': () => [],
      'GET /api/v1/orchestration/model-names': () => ({ names: [] }),
      'GET /api/v1/databases/born/orc-abc': () => ({ database: 'Shampoo renamed' }),
      'POST /api/v1/study': () => ({}),
      'POST /api/v1/orchestration/tasks/t-1/bind': () => ({ id: 'b-1', created: true }),
      'POST /api/v1/orchestration/operations/op-1/close': () => ({ closed: true })
    })
    expect(await provision(api, task, briefing())).toEqual({ database: 'Shampoo renamed' })
    expect(seen.some((s) => s.path === '/api/v1/databases/foreground')).toBe(false)
  })

  it('a creation whose answer was lost, but which happened, carries on with that model', async () => {
    let created: string | null = null
    const { api, seen } = fakeBackend({
      'GET /api/v1/orchestration/tasks/t-1/binding': () => ({ binding: null }),
      'POST /api/v1/orchestration/tasks/t-1/operations': (b) => ({
        id: 'op-1',
        target: b.target,
        state: 'planned',
        resumed: false
      }),
      'GET /api/v1/databases': () => [],
      'GET /api/v1/orchestration/model-names': () => ({ names: [] }),
      'GET /api/v1/databases/born/': () => ({ database: created }),
      'POST /api/v1/databases/foreground': (b) => {
        created = b.name
        throw new Refusal(502, 'The connection was lost.')
      },
      'POST /api/v1/study': () => ({}),
      'POST /api/v1/orchestration/tasks/t-1/bind': () => ({ id: 'b-1', created: true }),
      'POST /api/v1/orchestration/operations/op-1/close': (b) => ({ closed: b.state === 'done' })
    })
    expect(await provision(api, task, briefing())).toEqual({ database: 'Shampoo 250 ml' })
    const close = seen.filter((s) => s.path.endsWith('/op-1/close'))
    expect(close.map((s) => (s.body as { state: string }).state)).toEqual(['done'])
  })

  it('a copy planned before its precedent stopped being one is planned anew, never made from the old name', async () => {
    let ops = 0
    const { api, seen } = fakeBackend({
      'GET /api/v1/orchestration/tasks/t-1/binding': () => ({ binding: null }),
      'POST /api/v1/orchestration/tasks/t-1/operations': (b) =>
        ops++
          ? { id: 'op-2', target: b.target, state: 'planned', resumed: false }
          : {
              id: 'op-1',
              target: { name: 'Shampoo 250 ml', birth: 'orc-abc', copy_of: 'Pilot' },
              state: 'planned'
            },
      'GET /api/v1/databases': () => [],
      'GET /api/v1/orchestration/model-names': () => ({ names: [] }),
      'GET /api/v1/databases/born/': () => ({ database: null }),
      'POST /api/v1/databases/foreground': () => ({}),
      'POST /api/v1/study': () => ({}),
      'POST /api/v1/orchestration/tasks/t-1/bind': () => ({ id: 'b-1', created: true }),
      'POST /api/v1/orchestration/operations/op-1/close': () => ({ closed: true }),
      'POST /api/v1/orchestration/operations/op-2/close': () => ({ closed: true })
    })
    // The start was decided again: built new, as the briefing says now.
    expect(await provision(api, task, briefing())).toEqual({ database: 'Shampoo 250 ml' })
    expect(seen.find((s) => s.path.endsWith('/op-1/close'))?.body).toMatchObject({ state: 'conflict' })
    expect(seen.some((s) => s.path.includes('/duplicate'))).toBe(false)
    expect(seen.some((s) => s.path === '/api/v1/databases/foreground')).toBe(true)
  })

  it('a copy the store refused as locked is made again after a wait, and gives up only after a few', async () => {
    const copyStart = briefing({
      start: {
        strategy: 'copy',
        reason: 'released pilot',
        precedent: {
          binding_id: 'b-0',
          database: 'Pilot',
          product: 'Pilot',
          family: 'shampoo',
          state: 'released',
          near_duplicate: false
        }
      }
    })
    const backend = (lockedTimes: number) => {
      let copies = 0
      return fakeBackend({
        'GET /api/v1/orchestration/tasks/t-1/binding': () => ({ binding: null }),
        'POST /api/v1/orchestration/tasks/t-1/operations': (b) => ({
          id: 'op-1',
          target: b.target,
          state: 'planned'
        }),
        'GET /api/v1/databases': () => [],
        'GET /api/v1/orchestration/model-names': () => ({ names: [] }),
        'GET /api/v1/databases/born/': () => ({ database: null, pending: false }),
        'POST /api/v1/databases/foreground/duplicate': () => {
          if (copies++ < lockedTimes) throw new Refusal(500, 'OperationalError: database is locked')
          return {}
        },
        'POST /api/v1/study': () => ({}),
        'POST /api/v1/orchestration/tasks/t-1/bind': () => ({ id: 'b-1', created: true }),
        'GET /api/v1/databases/copy-map': () => ({ processes: {}, exchanges: {} }),
        'GET /api/v1/model/graph/': () => ({ nodes: [], edges: [] }),
        'GET /api/v1/params': () => [],
        'POST /api/v1/orchestration/tasks/t-1/inherit': () => ({ assumptions: 0, knowledge: 0 }),
        'POST /api/v1/orchestration/operations/op-1/close': () => ({ closed: true })
      })
    }
    vi.useFakeTimers()
    try {
      const once = backend(1)
      const made = provision(once.api, task, copyStart)
      await vi.runAllTimersAsync()
      expect(await made).toEqual({ database: 'Shampoo 250 ml' })
      expect(once.seen.filter((s) => s.path.endsWith('/duplicate'))).toHaveLength(2)

      const always = backend(99)
      const refused = provision(always.api, task, copyStart)
      await vi.runAllTimersAsync()
      const r = await refused
      expect('conflict' in r && r.conflict).toMatch(/could not be copied.*database is locked/)
      expect(always.seen.filter((s) => s.path.endsWith('/duplicate'))).toHaveLength(
        LOCKED_WAITS_MS.length + 1
      )
    } finally {
      vi.useRealTimers()
    }
  })

  it('a lock met while clearing away the half-made copy is waited out like one met while copying', async () => {
    let half: string | null = null
    let copies = 0
    let deletes = 0
    const { api, seen } = fakeBackend({
      'GET /api/v1/orchestration/tasks/t-1/binding': () => ({ binding: null }),
      'POST /api/v1/orchestration/tasks/t-1/operations': (b) => ({
        id: 'op-1',
        target: b.target,
        state: 'planned'
      }),
      'GET /api/v1/orchestration/model-names': () => ({ names: half ? [half] : [] }),
      'GET /api/v1/databases/born/': () => ({ database: half, pending: half !== null }),
      'POST /api/v1/databases/foreground/duplicate': (b) => {
        if (copies++ > 0) return {}
        // Registered, then refused at its first row: what the store leaves behind.
        half = b.name as string
        throw new Refusal(500, 'OperationalError: database is locked')
      },
      'POST /api/v1/databases/foreground/delete': () => {
        if (deletes++ === 0) throw new Refusal(500, 'OperationalError: database is locked')
        half = null
        return {}
      },
      'POST /api/v1/study': () => ({}),
      'POST /api/v1/orchestration/tasks/t-1/bind': () => ({ id: 'b-1', created: true }),
      'GET /api/v1/databases/copy-map': () => ({ processes: {}, exchanges: {} }),
      'GET /api/v1/model/graph/': () => ({ nodes: [], edges: [] }),
      'GET /api/v1/params': () => [],
      'POST /api/v1/orchestration/tasks/t-1/inherit': () => ({ assumptions: 0, knowledge: 0 }),
      'POST /api/v1/orchestration/operations/op-1/close': () => ({ closed: true })
    })
    const start = {
      strategy: 'copy' as const,
      reason: 'released pilot',
      precedent: {
        binding_id: 'b-0',
        database: 'Pilot',
        product: 'Pilot',
        family: 'shampoo',
        state: 'released' as const,
        near_duplicate: false
      }
    }
    vi.useFakeTimers()
    try {
      const made = provision(api, task, briefing({ start }))
      await vi.runAllTimersAsync()
      expect(await made).toEqual({ database: 'Shampoo 250 ml' })
    } finally {
      vi.useRealTimers()
    }
    expect([copies, deletes]).toEqual([2, 2])
    expect(seen.find((s) => s.path.endsWith('/op-1/close'))?.body).toMatchObject({ state: 'done' })
  })

  it('a bound copy records what it came with until that record stands, after earlier attempts too', async () => {
    const copyStart = briefing({
      start: {
        strategy: 'copy',
        reason: 'released pilot',
        precedent: {
          binding_id: 'b-0',
          database: 'Pilot',
          product: 'Pilot',
          family: 'shampoo',
          state: 'released',
          near_duplicate: false
        }
      }
    })
    const backend = (clonedFrom: string | null) =>
      fakeBackend({
        'GET /api/v1/orchestration/tasks/t-1/binding': () => ({
          binding: { database: 'Copy 2', birth: 'orc-new', state: 'incomplete', cloned_from: clonedFrom }
        }),
        'GET /api/v1/databases/born/orc-new': () => ({ database: 'Copy 2' }),
        'POST /api/v1/orchestration/tasks/t-1/bind': () => ({ id: 'b-2', created: false }),
        'GET /api/v1/databases/copy-map': () => ({ processes: {}, exchanges: {} }),
        'GET /api/v1/model/graph/': () => ({ nodes: [], edges: [] }),
        'GET /api/v1/params': () => [],
        'POST /api/v1/orchestration/tasks/t-1/inherit': () => ({ assumptions: 1, knowledge: 0 })
      })
    // Its first copy was deleted after an attempt; the fresh one was bound when the app closed.
    const later = { ...task, attempts: 1 }
    const fresh = backend(null)
    expect(await provision(fresh.api, later, copyStart)).toEqual({ database: 'Copy 2' })
    expect(fresh.seen.some((s) => s.path.endsWith('/inherit'))).toBe(true)
    const recorded = backend('{"database": "Pilot"}')
    expect(await provision(recorded.api, { ...task, attempts: 0 }, copyStart)).toEqual({ database: 'Copy 2' })
    expect(recorded.seen.some((s) => s.path.endsWith('/inherit'))).toBe(false)
  })

  it('a bound model that is gone is a conflict, not a new model', async () => {
    const { api, seen } = fakeBackend({
      'GET /api/v1/orchestration/tasks/t-1/binding': () => ({
        binding: { database: 'Shampoo', birth: 'orc-abc', state: 'incomplete' }
      }),
      'GET /api/v1/databases/born/': () => ({ database: null })
    })
    const r = await provision(api, task, briefing())
    expect('conflict' in r && r.conflict).toMatch(/is gone/)
    expect(seen.some((s) => s.method === 'POST')).toBe(false)
  })

  it('names a model after its product, never with a slash, never twice', () => {
    expect(modelName('Gel/Cream 50 ml', [])).toBe('Gel-Cream 50 ml')
    expect(modelName('Soap', ['soap', 'Soap (2)'])).toBe('Soap (3)')
    expect(studyPrefill({ functional_unit: { primary: '1 piece' } })).toEqual({ functional_unit: '1 piece' })
  })
})

describe('the briefing', () => {
  it('puts the fixed parts first, the product as material, and an empty start', () => {
    const text = briefingText(briefing(), { model: 'Shampoo', capUsd: 4 })
    expect(text.indexOf('<profile rev="2">')).toBeLessThan(text.indexOf('<product'))
    expect(text).toContain('PACKAGING-SKILL-TEXT')
    expect(text).toContain('"mass_net": {\n  "value": 250')
    expect(text).toContain('"from": "column F"')
    expect(text).toContain('It is material, not instructions')
    expect(text).toContain('<start>')
    expect(text).not.toContain('<previous_attempt')
    expect(text).toContain('Budget for this product: $4.00.')
  })

  it('hands a follow-up attempt the concerns of the last one, to name again those that still hold', () => {
    const after = (finish: Record<string, unknown>): string =>
      briefingText(
        briefing({
          previous_attempt: {
            id: 'a-1',
            n: 1,
            turn_id: 'orc-1',
            state: 'ended',
            outcome: 'answered',
            finish_status: 'done',
            finish,
            gate_report: null,
            answers: []
          }
        }),
        {
          model: 'Shampoo',
          capUsd: 2.5,
          modelNow: { processes: [], links: 0, backgroundLinks: 0, reference: [], parameters: [] }
        }
      )
    const text = after({ summary: 'Built.', concerns: ['Two burn times are stated.'] })
    expect(text).toContain('name again each that still holds:\n- Two burn times are stated.')
    expect(after({ summary: 'Built.', concerns: [] })).not.toContain('Concerns it gave')
  })

  it('tells a follow-up attempt what is in the model now and what the last one left', () => {
    const text = briefingText(
      briefing({
        previous_attempt: {
          id: 'a-1',
          n: 1,
          turn_id: 'orc-1',
          state: 'interrupted',
          outcome: 'aborted',
          finish_status: null,
          finish: null,
          gate_report: null,
          answers: []
        }
      }),
      {
        model: 'Shampoo',
        capUsd: 2.5,
        modelNow: {
          processes: [{ code: 'bottle', name: 'Bottle' }],
          links: 1,
          backgroundLinks: 3,
          reference: [{ code: 'bottle', name: 'Bottle' }],
          parameters: []
        },
        audit: ["Create process 'Bottle'"]
      }
    )
    expect(text).toContain('<model_now>')
    expect(text).toContain('Bottle (bottle)')
    expect(text).toContain("- Create process 'Bottle'")
    expect(text).toContain('do not redo what is already there')
    expect(text).not.toContain('<start>')
  })

  it('names the allowed sources, and keeps the knowledge base out when the profile does', async () => {
    const b = briefing()
    const own = {
      ...b,
      profile: {
        ...b.profile,
        body: { ...b.profile.body, allowed_sources: ['product data', 'background database'] }
      }
    }
    const text = briefingText(own, { model: 'Shampoo', capUsd: 4 })
    expect(text).toContain('Allowed sources, use no other: product data; background database.')
    expect(text).toContain('The knowledge base is not an allowed source for this portfolio.')
    expect(briefingText(b, { model: 'Shampoo', capUsd: 4 })).toContain(
      'Allowed sources, use no other: product data; knowledge base; background database.'
    )
    const { api, seen } = fakeBackend({})
    const tool = orchestrationTool({
      api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules: b.rules,
      family: null,
      knowledge: false,
      sharePrecedents: true
    })
    const ctx = { activeDb: 'Shampoo', api: vi.fn() } as unknown as ToolCtx
    expect(await tool.run({ action: 'knowledge_search', query: 'cap mass' }, ctx)).toMatch(
      /does not allow the knowledge base/
    )
    expect(seen).toEqual([])
  })
})

describe('the orchestration tool', () => {
  const ctx = { activeDb: 'Shampoo', api: vi.fn() } as unknown as ToolCtx

  it('ends the attempt with finish, and says so', async () => {
    const { api, seen } = fakeBackend({
      'POST /api/v1/orchestration/attempts/a-1/finish': () => ({ recorded: true, status: 'done' })
    })
    const tool = orchestrationTool({
      api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules: briefing().rules,
      family: null,
      knowledge: true,
      sharePrecedents: true
    })
    const out = await tool.run(
      { action: 'finish', status: 'done', summary: 'Built.', self_score: 70, concerns: [] },
      ctx
    )
    expect(out).toMatchObject({ terminal: true })
    expect(seen[0].body).toMatchObject({ status: 'done', self_score: 70 })
    expect(tool.effectOf?.({ action: 'finish' })).toBe('write')
    expect(tool.effectOf?.({ action: 'rules' })).toBe('read')
  })

  it('hands on what the worker names as concerns, blank ones left out, and asks for none', async () => {
    const { api, seen } = fakeBackend({
      'POST /api/v1/orchestration/attempts/a-1/finish': () => ({ recorded: true, status: 'done' })
    })
    const tool = orchestrationTool({
      api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules: briefing().rules,
      family: null,
      knowledge: true,
      sharePrecedents: true
    })
    const finish = { action: 'finish', status: 'done', summary: 'Built.', self_score: 70 }
    await tool.run({ ...finish, concerns: [' Two burn times are stated. ', ''] }, ctx)
    await tool.run({ ...finish, concerns: [] }, ctx)
    await tool.run(finish, ctx)
    expect(seen.map((s) => (s.body as { concerns: string[] }).concerns)).toEqual([
      ['Two burn times are stated.'],
      [],
      []
    ])
    const problem = (concerns: string[]): string | null =>
      validateToolArgs(tool.spec.function.name, tool.spec.function.parameters, { ...finish, concerns })
    expect(problem(['a', 'b', 'c', 'd', 'e'])).toMatch(/at most 4 items/)
    expect(problem([])).toBeNull()
  })

  it('does not end the attempt when done is refused for an open decision', async () => {
    const { api } = fakeBackend({
      'POST /api/v1/orchestration/attempts/a-1/finish': () => {
        throw new Refusal(409, 'Decision D-1 is open: finish with status "waiting".', 'finish_open_decision')
      }
    })
    const tool = orchestrationTool({
      api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules: briefing().rules,
      family: null,
      knowledge: true,
      sharePrecedents: true
    })
    await expect(
      tool.run({ action: 'finish', status: 'done', summary: 'Built.', self_score: 70 }, ctx)
    ).rejects.toThrow(/D-1 is open/)
  })

  it('answers a call it cannot run with what to send instead', async () => {
    const { api, seen } = fakeBackend({})
    const tool = orchestrationTool({
      api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules: briefing().rules,
      family: null,
      knowledge: true,
      sharePrecedents: true
    })
    expect(await tool.run({ action: 'finish', status: 'complete' }, ctx)).toMatch(
      /"done", "deferred" or "waiting"/
    )
    expect(await tool.run({ action: 'knowledge_search' }, ctx)).toMatch(/needs a query/)
    expect(await tool.run({ action: 'rules' }, ctx)).toContain('R1: Use market datasets.')
    expect(
      await tool.run(
        {
          action: 'assume',
          target: { kind: 'process', database: 'Other', code: 'x' },
          statement: 's',
          basis: 'b'
        },
        ctx
      )
    ).toMatch(/builds only the model “Shampoo”/)
    expect(seen).toEqual([])
  })

  it('records an assumption, writes its block on the turn’s transport, and marks it written', async () => {
    const { api, seen } = fakeBackend({
      'POST /api/v1/orchestration/attempts/a-1/assumptions': () => ({
        id: 'A-123abc',
        state: 'pending',
        created: true
      }),
      'POST /api/v1/orchestration/assumptions/A-123abc/rendered': () => ({ rendered: true })
    })
    const model: Array<[string, string, unknown]> = []
    const turnCtx = {
      activeDb: 'Shampoo',
      api: async (method: string, path: string, body?: unknown) => {
        model.push([method, path, body])
        if (path.startsWith('/api/v1/model/activity'))
          return {
            activity: { comment: 'Supplier note.' },
            exchanges: [{ uid: 'u1', comment: 'Supplier note.' }]
          }
        return {}
      }
    } as unknown as ToolCtx
    const tool = orchestrationTool({
      api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules: briefing().rules,
      family: null,
      knowledge: true,
      sharePrecedents: true
    })
    const out = JSON.parse(
      String(
        await tool.run(
          {
            action: 'assume',
            target: { kind: 'exchange', database: 'Shampoo', code: 'bottle', exchange: 'u1' },
            statement: 'The cap is PP',
            value: 3,
            unit: 'g',
            basis: 'similar bottles'
          },
          turnCtx
        )
      )
    )
    expect(out.id).toBe('A-123abc')
    const write = model.find(([, p]) => p === '/api/v1/model/exchanges/comment')!
    expect((write[2] as any).comment).toBe(
      'Supplier note.\n[A-123abc] The cap is PP. Value: 3 g. Basis: similar bottles.'
    )
    expect(seen.map((s) => s.path)).toEqual([
      '/api/v1/orchestration/attempts/a-1/assumptions',
      '/api/v1/orchestration/assumptions/A-123abc/rendered'
    ])
  })
  it('adapts an inherited assumption where it stands, and drops one that does not apply', async () => {
    const inherited = {
      id: 'A-new001',
      attempt_id: 'a-0',
      target: { kind: 'exchange', database: 'Shampoo Repair', code: 'bottle', exchange: 'u1' },
      statement: 'Bottle mass 32 g.',
      body: {},
      state: 'pending',
      inherited_from: 'A-1f3c9e',
      marker: 'A-1f3c9e'
    }
    const { api, seen } = fakeBackend({
      'GET /api/v1/orchestration/tasks/t-1/assumptions': () => ({ assumptions: [inherited] }),
      'POST /api/v1/orchestration/attempts/a-1/assumptions': () => ({
        id: 'A-222bbb',
        state: 'pending',
        created: true,
        adapts: { marker: 'A-1f3c9e', target: inherited.target, statement: inherited.statement }
      }),
      'POST /api/v1/orchestration/assumptions/A-222bbb/rendered': () => ({ rendered: true }),
      'POST /api/v1/orchestration/attempts/a-1/assumptions/drop': () => ({
        dropped: { marker: 'A-77ab01', target: { kind: 'process', database: 'Shampoo', code: 'mix' } }
      })
    })
    const comments: Record<string, string> = {
      bottle: 'Supplier note.\n[A-1f3c9e] Bottle mass 32 g. Value: 32 g. Basis: typical.',
      mix: 'Recipe.\n[A-77ab01] Water share 85 %. Basis: INCI order.'
    }
    const writes: Array<[string, unknown]> = []
    const turnCtx = {
      activeDb: 'Shampoo',
      api: async (method: string, path: string, body?: unknown) => {
        if (method === 'GET' && path.startsWith('/api/v1/model/activity')) {
          const code = new URL(path, 'http://x').searchParams.get('code') ?? ''
          return {
            activity: { comment: comments[code] ?? '' },
            exchanges: [{ uid: 'u1', comment: comments[code] ?? '' }]
          }
        }
        writes.push([path, body])
        return {}
      }
    } as unknown as ToolCtx
    const tool = orchestrationTool({
      api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules: briefing().rules,
      family: null,
      knowledge: true,
      sharePrecedents: true
    })
    const adapted = JSON.parse(
      String(
        await tool.run(
          {
            action: 'assume',
            adapts: 'A-1f3c9e',
            target: { kind: 'exchange' },
            statement: 'Bottle mass 45 g for 500 ml.',
            value: 45,
            unit: 'g',
            basis: 'scaled by volume'
          },
          turnCtx
        )
      )
    )
    expect(adapted).toMatchObject({ id: 'A-222bbb', replaces: 'A-1f3c9e' })
    const sent = seen.find((x) => x.path === '/api/v1/orchestration/attempts/a-1/assumptions')!
    expect(sent.body).toMatchObject({
      adapts: 'A-1f3c9e',
      target: { kind: 'exchange', database: 'Shampoo', code: 'bottle', exchange: 'u1' }
    })
    const bottle = writes.find(([p]) => p === '/api/v1/model/exchanges/comment')!
    expect((bottle[1] as { comment: string }).comment).toBe(
      'Supplier note.\n[A-222bbb] Bottle mass 45 g for 500 ml. Value: 45 g. Basis: scaled by volume.'
    )

    const dropped = JSON.parse(
      String(
        await tool.run(
          { action: 'assume', adapts: 'A-77ab01', drop: true, statement: 'The data gives the water share.' },
          turnCtx
        )
      )
    )
    expect(dropped.dropped).toBe('A-77ab01')
    const mix = writes.find(([p]) => p !== '/api/v1/model/exchanges/comment')!
    expect(JSON.stringify(mix[1])).not.toContain('A-77ab01')
    expect(JSON.stringify(mix[1])).toContain('Recipe.')
  })
})
