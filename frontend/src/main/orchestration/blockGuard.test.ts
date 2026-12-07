import { describe, expect, it } from 'vitest'

import type { ToolCtx } from '../ai/tools'
import { checkAssumptions } from './assumptions'
import { keepBlocks, keepingBlocks, UNCHECKED } from './blockGuard'
import type { Transport } from './coreCalls'
import type { Assumption } from './runRecords'
import { fakeBackend, type Seen } from './test/fakeBackend'
import { orchestrationTool } from './tool'

/**
 * Assumption blocks in a batch worker's model: a rewrite of the comment or description keeps the blocks of
 * the assumptions that stand, `assume` takes out the ones it replaces or drops, and the gate asks for an
 * own assumption that was replaced no more.
 */

const A = '[A-aaaaaa] SLES is 10 % of the recipe. Value: 0.1. Basis: typical recipes.'
const B = '[A-bbbbbb] Cap is PP. Basis: label.'

describe('keeping blocks in a rewritten text', () => {
  const standing = new Set(['A-aaaaaa', 'A-bbbbbb'])

  it('puts back a block the new text left out, at the end, and leaves the rest as written', () => {
    expect(keepBlocks(`Old note.\n${A}\n${B}`, 'New note on the formula.', standing)).toBe(
      `New note on the formula.\n${A}\n${B}`
    )
    expect(keepBlocks(`${A}`, '', standing)).toBe(A)
    expect(keepBlocks(`Note.\n${A}`, `Rewritten.\n${A}\nMore.`, standing)).toBe(`Rewritten.\n${A}\nMore.`)
  })

  it('takes a retyped line of a standing assumption for its block, once', () => {
    const typed = '[A-aaaaaa] SLES is 12 % (changed by hand)'
    expect(keepBlocks(`Note.\n${A}`, `${typed}\nNote.\n${typed}`, standing)).toBe(`${A}\nNote.`)
  })

  it('lets go of what no assumption that stands explains: a replaced block, a hand-typed marker', () => {
    expect(keepBlocks(`Note.\n${A}\n[A-cccccc] typed by hand`, 'Note.', standing)).toBe(`Note.\n${A}`)
    expect(keepBlocks(`Note.\n${A}`, 'Note.', new Set(['A-bbbbbb']))).toBe('Note.')
    expect(keepBlocks('No block here.', 'Something else.', standing)).toBe('Something else.')
  })
})

const own = (id: string, statement: string, target: Assumption['target'], body = {}): Assumption => ({
  id,
  attempt_id: 'a-1',
  target,
  statement,
  body,
  state: 'rendered'
})
const sles = { kind: 'parameter' as const, database: 'Shampoo', name: 'w_sles' }

/** The model behind a worker's transport: a parameter's description and one exchange's comment, as stored. */
function world(records: Assumption[], texts: { w_sles: string; u1: string }) {
  const stored = { ...texts }
  const { api, seen } = fakeBackend({
    'GET /api/v1/orchestration/tasks/t-1/assumptions': () => ({ assumptions: records }),
    'GET /api/v1/params': () => [{ name: 'w_sles', description: stored.w_sles }, { name: 'other' }],
    'GET /api/v1/model/activity': () => ({
      activity: { comment: '' },
      exchanges: [{ uid: 'u1', comment: stored.u1 }]
    }),
    'GET /api/v1/model/graph/': () => ({ nodes: [{ code: 'bottle' }], edges: [] }),
    'POST /api/v1/params/bulk': (b) => {
      for (const p of b.parameters) if (p.name === 'w_sles' && p.description) stored.w_sles = p.description
      return { parameters: [] }
    },
    'POST /api/v1/params': (b) => {
      if (typeof b.description === 'string') stored.w_sles = b.description
      return { parameters: [] }
    },
    'POST /api/v1/model/exchanges/comment': (b) => {
      stored.u1 = b.comment
      return {}
    }
  })
  return { api, seen, stored }
}

const sent = (seen: Seen[], path: string): any => seen.filter((s) => s.path === path).at(-1)?.body

describe('the worker’s transport', () => {
  const records = [own('A-aaaaaa', 'SLES is 10 % of the recipe.', sles)]

  it('keeps the blocks when a tool rewrites a description or a comment', async () => {
    const { api, seen, stored } = world(records, { w_sles: `Mass share.\n${A}`, u1: `Supplier.\n${A}` })
    const guarded = keepingBlocks(api, 't-1')
    await guarded('POST', '/api/v1/params', {
      database: 'Shampoo',
      name: 'w_sles',
      description: 'Rewritten.'
    })
    expect(stored.w_sles).toBe(`Rewritten.\n${A}`)
    await guarded('POST', '/api/v1/params/bulk', {
      database: 'Shampoo',
      parameters: [
        { name: 'other', amount: 2 },
        { name: 'w_sles', description: 'Rewritten again.' },
        { name: 'gone', action: 'delete' }
      ]
    })
    expect(sent(seen, '/api/v1/params/bulk').parameters).toEqual([
      { name: 'other', amount: 2 },
      { name: 'w_sles', description: `Rewritten again.\n${A}` },
      { name: 'gone', action: 'delete' }
    ])
    await guarded('POST', '/api/v1/model/exchanges/comment', {
      activity_database: 'Shampoo',
      activity_code: 'bottle',
      uid: 'u1',
      comment: 'Bottle from the spec sheet.'
    })
    expect(stored.u1).toBe(`Bottle from the spec sheet.\n${A}`)
  })

  it('sends every other request as it is, and a target the backend does not know for its own answer', async () => {
    const { api, seen } = world(records, { w_sles: A, u1: '' })
    const guarded = keepingBlocks(api, 't-1')
    const plain = { database: 'Shampoo', name: 'w_sles', amount: 3 }
    await guarded('POST', '/api/v1/params', plain)
    expect(sent(seen, '/api/v1/params')).toBe(plain)
    expect(seen.map((s) => s.path)).toEqual(['/api/v1/params'])
    const lost = { activity_database: 'Shampoo', activity_code: 'bottle', uid: 'u9', comment: 'x' }
    await guarded('POST', '/api/v1/model/exchanges/comment', lost)
    expect(sent(seen, '/api/v1/model/exchanges/comment')).toBe(lost)
    const nowhere: Transport = async (m, p, b, h) =>
      p.startsWith('/api/v1/model/activity?')
        ? { status: 404, body: { error: { message: 'No process “gone”.' } } }
        : api(m, p, b, h)
    const gone = { database: 'Shampoo', code: 'gone', comment: 'x' }
    await keepingBlocks(nowhere, 't-1')('POST', '/api/v1/model/activities/fields', gone)
    expect(sent(seen, '/api/v1/model/activities/fields')).toBe(gone)
  })

  it('writes nothing when the blocks cannot be checked, and says to send it again', async () => {
    const { api, stored } = world(records, { w_sles: `Mass share.\n${A}`, u1: '' })
    const recordsDown: Transport = async (m, p, b, h) =>
      p.includes('/assumptions') ? { status: 500, body: { error: { message: 'down' } } } : api(m, p, b, h)
    const desc = { database: 'Shampoo', name: 'w_sles', description: 'New.' }
    expect(await keepingBlocks(recordsDown, 't-1')('POST', '/api/v1/params', desc)).toBe(UNCHECKED)
    const textDown: Transport = async (m, p, b, h) =>
      m === 'GET' && p.startsWith('/api/v1/params') ? { status: 0, body: null } : api(m, p, b, h)
    expect(await keepingBlocks(textDown, 't-1')('POST', '/api/v1/params', desc)).toBe(UNCHECKED)
    expect(stored.w_sles).toBe(`Mass share.\n${A}`)
  })

  it('lets assume take out the block it replaces, through the same transport', async () => {
    const recs = [own('A-aaaaaa', 'SLES is 10 % of the recipe.', sles)]
    const { api, stored } = world(recs, { w_sles: `Mass share.\n${A}`, u1: '' })
    const records = fakeBackend({
      'GET /api/v1/orchestration/tasks/t-1/assumptions': () => ({ assumptions: recs }),
      'POST /api/v1/orchestration/attempts/a-1/assumptions': () => ({
        id: 'A-dddddd',
        state: 'pending',
        created: true,
        adapts: { marker: 'A-aaaaaa', target: sles, statement: 'SLES is 10 % of the recipe.' }
      }),
      'POST /api/v1/orchestration/assumptions/A-dddddd/rendered': () => ({ rendered: true })
    })
    // The turn's transport, as the tool session hands the body on: the same object reaches the guard.
    const guarded = keepingBlocks(api, 't-1')
    const ctx = {
      activeDb: 'Shampoo',
      api: async (method: string, path: string, body?: unknown) =>
        (await guarded(method, path, body, { 'X-Prism-Turn': 'orc-1' })).body
    } as unknown as ToolCtx
    const tool = orchestrationTool({
      api: records.api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules: { rev: 1, rules: [], skills: [] },
      family: null,
      knowledge: true,
      sharePrecedents: true
    })
    const out = JSON.parse(
      String(
        await tool.run(
          {
            action: 'assume',
            adapts: 'A-aaaaaa',
            statement: 'Recipe shares: SLES 12 %.',
            value: 0.12,
            basis: 'INCI order'
          },
          ctx
        )
      )
    )
    // Without a target it goes where the replaced one stood, and the old line is gone, not kept.
    expect(out).toMatchObject({ id: 'A-dddddd', replaces: 'A-aaaaaa' })
    expect(stored.w_sles).toBe(
      'Mass share.\n[A-dddddd] Recipe shares: SLES 12 %. Value: 0.12. Basis: INCI order.'
    )
  })

  it('takes a replaced one’s leftover line out on drop, and says the one that replaced it stands', async () => {
    const recs = [
      own('A-aaaaaa', 'SLES is 10 % of the recipe.', sles, { adapted_as: 'A-dddddd' }),
      own('A-dddddd', 'SLES 12 %.', sles)
    ]
    const left = `Mass share.\n[A-dddddd] SLES 12 %.\n${A}`
    const { api, stored } = world(recs, { w_sles: left, u1: '' })
    const records = fakeBackend({
      'POST /api/v1/orchestration/attempts/a-1/assumptions/drop': () => ({
        dropped: { marker: 'A-aaaaaa', target: sles, statement: 'SLES is 10 % of the recipe.' },
        replaced_by: 'A-dddddd'
      })
    })
    const guarded = keepingBlocks(api, 't-1')
    const ctx = {
      activeDb: 'Shampoo',
      api: async (method: string, path: string, body?: unknown) => (await guarded(method, path, body)).body
    } as unknown as ToolCtx
    const tool = orchestrationTool({
      api: records.api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules: { rev: 1, rules: [], skills: [] },
      family: null,
      knowledge: true,
      sharePrecedents: true
    })
    const out = JSON.parse(
      String(
        await tool.run({ action: 'assume', adapts: 'A-aaaaaa', drop: true, statement: 'Left over.' }, ctx)
      )
    )
    expect(out.note).toBe(
      '[A-aaaaaa] had been replaced by [A-dddddd] already, which stands: only its old line went.'
    )
    expect(stored.w_sles).toBe('Mass share.\n[A-dddddd] SLES 12 %.')
  })
})

describe('the assumptions gate with replaced and dropped ones', () => {
  function gateWorld(text: string) {
    return fakeBackend({
      'GET /api/v1/model/graph/': () => ({ nodes: [], edges: [] }),
      'GET /api/v1/params': () => [{ name: 'w_sles', description: text }]
    }).api
  }
  const replaced = own('A-aaaaaa', 'SLES 10 %.', sles, { adapted_as: 'A-dddddd' })
  const dropped = own('A-eeeeee', 'Fragrance 1 %.', sles, { dropped: 'No fragrance on the label.' })
  const now = own('A-dddddd', 'SLES 12 %.', sles, { adapts: 'A-aaaaaa' })

  it('asks for the block of the one that replaced it, not for the old one', async () => {
    const r = await checkAssumptions(gateWorld('[A-dddddd] SLES 12 %.'), 'Shampoo', [replaced, dropped, now])
    expect(r).toEqual({ ok: true, detail: '1 assumption(s) in the model.' })
  })

  it('names a missing block with the marker to record it again or drop it', async () => {
    const r = await checkAssumptions(gateWorld('Rewritten by hand.'), 'Shampoo', [replaced, now])
    expect(r.ok).toBe(false)
    expect(r.detail).toContain('A-dddddd (“SLES 12 %.”)')
    expect(r.detail).toContain('adapts: "A-dddddd"')
    expect(r.detail).not.toContain('A-aaaaaa')
  })

  it('fails while a replaced or dropped marker is still in the model', async () => {
    const text = '[A-dddddd] SLES 12 %.\n[A-aaaaaa] SLES 10 %.\n[A-eeeeee] Fragrance 1 %.'
    const r = await checkAssumptions(gateWorld(text), 'Shampoo', [replaced, dropped, now])
    expect(r.ok).toBe(false)
    expect(r.detail).toMatch(/\[A-aaaaaa\] \(“SLES 10 %\.”, replaced by \[A-dddddd\]\)/)
    expect(r.detail).toMatch(/\[A-eeeeee\] \(“Fragrance 1 %\.”, dropped\)/)
    expect(r.detail).toMatch(/adapts: "<marker>" and drop: true takes the line out/)
  })
})
