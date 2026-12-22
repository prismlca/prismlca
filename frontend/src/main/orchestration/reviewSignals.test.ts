import { describe, expect, it, vi } from 'vitest'

import type { ToolCtx } from '../ai/tools'
import { collectSignals, elasticities, sharesOf } from './reviewSignals'
import type { Assumption } from './runRecords'
import { fakeBackend, Refusal } from './test/fakeBackend'
import { orchestrationTool } from './tool'

/**
 * What the gates measure for the review priority: each standing assumption's share of the lead result, the
 * health counts, the findings left open and the results; and a decision need that joins its family's group.
 */

const assumption = (
  id: string,
  target: Assumption['target'],
  extra: Partial<Assumption> = {}
): Assumption => ({
  id,
  attempt_id: 'a-1',
  target,
  statement: id,
  body: {},
  state: 'rendered',
  ...extra
})

const tree = {
  meta: { total: 2.0, inputs: { 'uid-bottle': 0.5 } },
  tree: {
    db: 'Shampoo',
    c: 'sold',
    imp: 2.0,
    shr: 1,
    ch: [
      { db: 'Shampoo', c: 'fill', imp: 1.0, shr: 0.5, x: 'uid-fill', ch: [] },
      {
        db: 'Shampoo',
        c: 'pack',
        imp: 0.4,
        shr: 0.2,
        x: 'uid-pack',
        ch: [{ db: 'eco', c: 'pp', imp: 0.398, shr: 0.199 }]
      },
      // The same process reached a second way: its share is the sum.
      { db: 'Shampoo', c: 'fill', imp: 0.2, shr: 0.1, x: 'uid-fill-2' }
    ]
  }
}

describe('the share of an assumption', () => {
  it('is exact for an input from outside, summed over the tree inside, unknown where the tree cannot place it', () => {
    const out = sharesOf(tree, 'Shampoo', [
      assumption('A-1', { kind: 'exchange', database: 'Shampoo', code: 'pack', exchange: 'uid-bottle' }),
      assumption('A-2', { kind: 'exchange', database: 'Shampoo', code: 'sold', exchange: 'uid-fill' }),
      assumption('A-3', { kind: 'process', database: 'Shampoo', code: 'fill' }),
      assumption('A-4', { kind: 'exchange', database: 'Shampoo', code: 'pack', exchange: 'uid-tiny' }),
      assumption('A-5', { kind: 'exchange', database: 'Shampoo', code: 'gone', exchange: 'uid-x' }),
      // A direct emission of the root: not in the tree, and what the root carries itself is a net figure.
      assumption('A-7', { kind: 'exchange', database: 'Shampoo', code: 'sold', exchange: 'uid-co2' }),
      assumption('A-6', { kind: 'parameter', database: 'Shampoo', name: 'mass' })
    ])
    expect(out).toEqual([
      { id: 'A-1', share: 0.25, share_basis: 'exact' },
      { id: 'A-2', share: 0.5, share_basis: 'tree' },
      { id: 'A-3', share: expect.closeTo(0.6), share_basis: 'tree' },
      { id: 'A-4', share: null, share_basis: 'not in the analysis' },
      { id: 'A-5', share: null, share_basis: 'not in the analysis' },
      { id: 'A-7', share: null, share_basis: 'not in the analysis' },
      { id: 'A-6', share: null, share_basis: 'not in the sensitivity run' }
    ])
  })

  it('of a parameter is the result’s relative change per relative change, the larger side', () => {
    const run = {
      baseline: [2.0],
      entries: [
        // Scales half the result: ±10 % moves it ±5 %.
        { param: 'mass', base: 1, low_value: 0.9, high_value: 1.1, low: [1.9], high: [2.1] },
        // Its rule cut the high side to +5 %: that side is measured on the step it made.
        { param: 'loss', base: 0.2, low_value: 0.18, high_value: 0.21, low: [1.98], high: [2.04] },
        // Divides: more than the whole result moves, held at 1.
        { param: 'yield', base: 0.5, low_value: 0.45, high_value: 0.55, low: [2.5], high: [1.7] },
        // The rule left it no room either way.
        { param: 'fixed', base: 3, low_value: 3, high_value: 3, low: [2.0], high: [2.0] }
      ]
    }
    const e = elasticities(run)
    expect(e.get('mass')).toBeCloseTo(0.5)
    expect(e.get('loss')).toBeCloseTo(0.4)
    expect(e.get('yield')).toBe(1)
    expect(e.has('fixed')).toBe(false)
    expect(elasticities({ ...run, baseline: [0] }).size).toBe(0)

    const out = sharesOf(
      null,
      'Shampoo',
      [
        assumption('A-1', { kind: 'parameter', database: 'Shampoo', name: 'mass' }),
        assumption('A-2', { kind: 'parameter', database: 'Shampoo', name: 'fixed' }),
        assumption('A-3', { kind: 'parameter', database: 'Other', name: 'mass' })
      ],
      e
    )
    expect(out).toEqual([
      { id: 'A-1', share: expect.closeTo(0.5), share_basis: 'sensitivity' },
      { id: 'A-2', share: null, share_basis: 'not in the sensitivity run' },
      { id: 'A-3', share: null, share_basis: 'not in the sensitivity run' }
    ])
  })

  it('stays unknown without an analysis or with a zero result', () => {
    const a = [assumption('A-1', { kind: 'process', database: 'Shampoo', code: 'fill' })]
    expect(sharesOf(null, 'Shampoo', a)[0].share).toBeNull()
    expect(sharesOf({ ...tree, meta: { total: 0 } }, 'Shampoo', a)[0].share).toBeNull()
  })
})

describe('the signals of a published model', () => {
  it('count only the assumptions still in the model, and the findings left open', async () => {
    const { api, seen } = fakeBackend({
      'GET /api/v1/model/graph/': () => ({ nodes: [{ code: 'fill' }], edges: [] }),
      'GET /api/v1/model/activity': () => ({ activity: { comment: '[A-0000a1] water 90 %' }, exchanges: [] }),
      'GET /api/v1/params': () => [],
      'POST /api/v1/calc/contribution': () => tree
    })
    const signals = await collectSignals(
      api,
      'Shampoo',
      {
        health: { errors: 0, warnings: 3 },
        reference: { code: 'sold', name: 'Shampoo, sold', unit: 'unit' },
        results: [{ method: ['GWP'], score: 2.0, unit: 'kg CO2-Eq' }],
        review: {
          review_id: 'r',
          model_fingerprint: 'f',
          fp_schema: 1,
          complete: true,
          gaps: [],
          partial: false,
          tagged: true,
          no_findings: false,
          findings: [
            { id: 'F1', finding: 'a', resolution: 'fixed', reason: null },
            { id: 'F2', finding: 'b', grade: 'blocking', resolution: 'open', reason: 'no data' },
            { id: 'F3', finding: 'c', resolution: 'open', reason: 'no data' },
            { id: 'F4', finding: 'd', grade: 'blocking', resolution: 'rejected', reason: 'wrong' }
          ],
          unresolved: []
        }
      },
      ['GWP'],
      [
        assumption('A-0000a1', { kind: 'process', database: 'Shampoo', code: 'fill' }),
        assumption('A-0000a2', { kind: 'process', database: 'Shampoo', code: 'pack' }) // replaced, not in the model
      ]
    )
    expect(signals.assumptions).toEqual([{ id: 'A-0000a1', share: expect.closeTo(0.6), share_basis: 'tree' }])
    expect(signals.review).toEqual({
      findings: 4,
      open: [
        { id: 'F2', finding: 'b', grade: 'blocking' },
        { id: 'F3', finding: 'c', grade: null }
      ]
    })
    expect(signals.health).toEqual({ errors: 0, warnings: 3 })
    expect(signals.reference).toEqual({ code: 'sold', amount: 1, unit: 'unit', name: 'Shampoo, sold' })
    expect(seen.find((s) => s.path === '/api/v1/calc/contribution')?.body).toMatchObject({
      database: 'Shampoo',
      code: 'sold',
      method: ['GWP']
    })
  })

  it('vary only the assumed parameters the model has, in one sensitivity run', async () => {
    const { api, seen } = fakeBackend({
      'GET /api/v1/model/graph/': () => ({ nodes: [], edges: [] }),
      'GET /api/v1/params': () => [
        { name: 'mass', description: '[A-0000b1] 250 g' },
        { name: 'water', description: '[A-0000b2] 80 %' }
      ],
      'POST /api/v1/calc/sensitivity/tornado': () => ({
        baseline: [2.0],
        entries: [{ param: 'mass', base: 0.25, low_value: 0.225, high_value: 0.275, low: [1.8], high: [2.2] }]
      })
    })
    const signals = await collectSignals(
      api,
      'Shampoo',
      { reference: { code: 'sold' } },
      ['GWP'],
      [
        assumption('A-0000b1', { kind: 'parameter', database: 'Shampoo', name: 'mass' }),
        // Its marker stands, but the parameter was renamed: the run is not asked for a name it would refuse.
        assumption('A-0000b2', { kind: 'parameter', database: 'Shampoo', name: 'water_share' })
      ]
    )
    expect(signals.assumptions).toEqual([
      { id: 'A-0000b1', share: expect.closeTo(1), share_basis: 'sensitivity' },
      { id: 'A-0000b2', share: null, share_basis: 'not in the sensitivity run' }
    ])
    expect(seen.find((s) => s.path === '/api/v1/calc/sensitivity/tornado')?.body).toEqual({
      database: 'Shampoo',
      code: 'sold',
      methods: [['GWP']],
      delta: 0.1,
      params: ['mass']
    })
    expect(seen.some((s) => s.path === '/api/v1/calc/contribution')).toBe(false)
  })

  it('leave a share unknown when its measurement fails', async () => {
    const { api } = fakeBackend({
      'GET /api/v1/model/graph/': () => ({ nodes: [{ code: 'fill' }], edges: [] }),
      'GET /api/v1/model/activity': () => ({ activity: { comment: '[A-0000c1] x' }, exchanges: [] }),
      'GET /api/v1/params': () => [{ name: 'mass', description: '[A-0000c2] y' }],
      'POST /api/v1/calc/contribution': () => {
        throw new Refusal(409, 'The calculation failed.', 'calc_failed')
      },
      'POST /api/v1/calc/sensitivity/tornado': () => {
        throw new Refusal(409, 'The calculation failed.', 'calc_failed')
      }
    })
    const signals = await collectSignals(
      api,
      'Shampoo',
      { reference: { code: 'sold' } },
      ['GWP'],
      [
        assumption('A-0000c1', { kind: 'process', database: 'Shampoo', code: 'fill' }),
        assumption('A-0000c2', { kind: 'parameter', database: 'Shampoo', name: 'mass' })
      ]
    )
    expect(signals.assumptions.map((a) => a.share)).toEqual([null, null])
  })

  it('ask for no analysis when no assumption stands', async () => {
    const { api, seen } = fakeBackend({})
    const signals = await collectSignals(api, 'Shampoo', {}, ['GWP'], [])
    expect(signals.assumptions).toEqual([])
    expect(seen).toEqual([])
  })
})

describe('a decision need of the family', () => {
  const ctx = { activeDb: 'Shampoo', api: vi.fn() } as unknown as ToolCtx
  const tool = (api: ReturnType<typeof fakeBackend>['api']) =>
    orchestrationTool({
      api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules: { rev: 1, rules: [], skills: [] },
      family: 'Shampoo',
      knowledge: true,
      sharePrecedents: true
    })

  it('passes the refusal that names a similar one on, and joins it with same_as', async () => {
    const message =
      'Another product of this family already waits for a similar decision — D-1: “Pump: PP or HDPE?”.'
    const { api, seen } = fakeBackend({
      'POST /api/v1/orchestration/attempts/a-1/decisions': (body) => {
        if (!body.same_as) throw new Refusal(409, message, 'decision_similar')
        return { id: 'D-2', created: true, group_id: 'D-1' }
      }
    })
    const ask = { action: 'need_decision', question: 'Which pump material?', affects: 'x', consequence: 'y' }
    expect(await tool(api).run(ask, ctx)).toBe(message)
    expect(await tool(api).run({ ...ask, same_as: 'D-1' }, ctx)).toMatch(/^Recorded as D-2 with D-1\./)
    expect(seen[1].body).toMatchObject({ same_as: 'D-1', distinct_from: [] })
  })

  it('lets any other refusal through as an error', async () => {
    const { api } = fakeBackend({
      'POST /api/v1/orchestration/attempts/a-1/decisions': () => {
        throw new Refusal(409, 'This attempt has already ended.', 'attempt_ended')
      }
    })
    await expect(
      tool(api).run({ action: 'need_decision', question: 'q?', affects: 'x', consequence: 'y' }, ctx)
    ).rejects.toThrow(/already ended/)
  })
})
