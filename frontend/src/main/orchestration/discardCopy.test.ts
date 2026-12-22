import { describe, expect, it, vi } from 'vitest'

import type { ToolCtx } from '../ai/tools'
import type { TaskStart } from './consistencyRecords'
import { discarder, type DiscardDeps } from './discardCopy'
import { copyStartBlock } from './precedentBriefing'
import { fakeBackend, Refusal } from './test/fakeBackend'
import { orchestrationTool } from './tool'

/**
 * A follower whose copy is no fitting start discards it: the records first, then the model emptied and its
 * study filled in again, and the worker told what a model built new is briefed with.
 */

const start: TaskStart = {
  strategy: 'copy',
  reason: 'A copy of the closest released model of its family, to adapt.',
  precedent: {
    binding_id: 'b-1',
    database: 'Shampoo Mild model',
    product: 'Shampoo Mild',
    family: 'Shampoo',
    state: 'needs_review',
    near_duplicate: false,
    assumptions: [{ marker: 'A-1', statement: 'The cap weighs 3 g.' }]
  }
}
const R = '/api/v1/orchestration/tasks/t-1/discard-copy'
const recorded = {
  database: 'Bar model',
  precedent: start.precedent,
  assumptions: 2,
  knowledge: 1,
  already: false
}

/** The backend's discard: `check` says whether it may, the call without it records; recorded once, `already`. */
const discardRoute = (opts: { failRecord?: () => boolean; loseAnswer?: () => boolean } = {}) => {
  let done = false
  return (body: { check?: boolean }) => {
    if (done) return { ...recorded, assumptions: 0, knowledge: 0, already: true }
    if (body.check) return recorded
    if (opts.failRecord?.()) throw new Refusal(500, 'The database is locked.')
    done = true
    if (opts.loseAnswer?.()) throw new Refusal(502, 'The answer was lost.')
    return recorded
  }
}

const backend = (routes: Parameters<typeof fakeBackend>[0] = {}) =>
  fakeBackend({
    [`POST ${R}`]: discardRoute(),
    'POST /api/v1/model/fingerprint': () => ({ model: 'copy-hash', schema: 1 }),
    'POST /api/v1/model/empty': () => ({ changed: true }),
    'POST /api/v1/study': () => ({}),
    'GET /api/v1/study/comparison-brief': () => ({ markdown: '# Shampoo Mild model\nBottle, formulation.' }),
    ...routes
  })

const deps = (api: DiscardDeps['api'], onEmptied?: (db: string) => void): DiscardDeps => ({
  api,
  taskId: 't-1',
  attemptId: 'a-1',
  turn: 'turn-1',
  profile: { purpose: 'Compare the range.', country_of_sale: 'DE' } as DiscardDeps['profile'],
  start,
  onEmptied
})
const calls = (seen: Array<{ method: string; path: string }>) =>
  seen.map((s) => `${s.method} ${s.path.split('?')[0]}`)

describe('discarding the copy', () => {
  it('asks first, empties the model, then records it, fills in its study and briefs as for a new model', async () => {
    const { api, seen } = backend()
    const emptied = vi.fn()
    const out = await discarder(deps(api, emptied))('Five of seven inputs are for a liquid.')
    expect(calls(seen)).toEqual([
      `POST ${R}`,
      'POST /api/v1/model/fingerprint',
      'POST /api/v1/model/empty',
      `POST ${R}`,
      'POST /api/v1/study',
      'GET /api/v1/study/comparison-brief'
    ])
    expect(seen[0].body).toEqual({
      attempt_id: 'a-1',
      reason: 'Five of seven inputs are for a liquid.',
      check: true
    })
    expect(seen[2].body).toEqual({ database: 'Bar model', source: 'ai', expect_model: 'copy-hash' })
    expect(seen[2].headers).toEqual({ 'X-Prism-Turn': 'turn-1' })
    expect(seen[3].body).toMatchObject({ check: false })
    expect(seen[4].body).toMatchObject({ database: 'Bar model', goal: 'Compare the range.', geography: 'DE' })
    expect(emptied).toHaveBeenCalledWith('Bar model')
    expect(out).toMatch(/^Discarded\.\nThe model “Bar model” is empty now except for its study/)
    expect(out).toContain('2 assumption(s)')
    expect(out).toContain('<precedent database="Shampoo Mild model">')
    expect(out).toContain('Bottle, formulation.')
    expect(out).not.toContain('# Shampoo Mild model')
  })

  it('never empties again once the discard is recorded', async () => {
    const { api, seen } = backend()
    const discard = discarder(deps(api))
    await discard('r')
    const before = seen.length
    expect(await discard('r')).toContain('nothing was emptied again')
    expect(calls(seen.slice(before))).toEqual([`POST ${R}`])
  })

  it('asks again with the copy’s hash after a lost answer, and empties nothing built since', async () => {
    let hash = 'copy-hash'
    const empties: unknown[] = []
    const { api } = backend({
      'POST /api/v1/model/fingerprint': () => ({ model: hash, schema: 1 }),
      'POST /api/v1/model/empty': (body) => {
        empties.push(body)
        if (empties.length === 1) throw new Refusal(502, 'The answer was lost.')
        throw new Refusal(409, 'It changed since it was asked to be emptied.', 'empty_precondition')
      }
    })
    const discard = discarder(deps(api))
    expect(await discard('r')).toContain('could not be emptied, or its answer was lost')
    hash = 'rebuilt-hash' // the worker built on the model meanwhile
    expect(await discard('r')).toContain('changed since you first asked to discard it: nothing was emptied')
    expect(empties).toEqual([
      expect.objectContaining({ expect_model: 'copy-hash' }),
      expect.objectContaining({ expect_model: 'copy-hash' })
    ])
  })

  it('fills in the study when the record went through but its answer was lost', async () => {
    let lose = true
    const { api, seen } = backend({ [`POST ${R}`]: discardRoute({ loseAnswer: () => lose }) })
    const discard = discarder(deps(api))
    expect(await discard('r')).toContain('recording the discard failed')
    lose = false
    const out = await discard('r')
    expect(out).toMatch(/^Discarded\.\nThe model “Bar model” is empty now except for its study/)
    expect(seen.filter((s) => s.path === '/api/v1/study')).toHaveLength(1)
    expect(seen.filter((s) => s.path === '/api/v1/model/empty')).toHaveLength(1)
    expect(await discard('r')).toContain('nothing was emptied again')
  })

  it('records nothing when the emptying failed, and empties when asked again', async () => {
    let fail = true
    const { api, seen } = backend({
      'POST /api/v1/model/empty': () => {
        if (fail) throw new Refusal(409, 'Other databases draw on processes of it.', 'empty_breaks_links')
        return { changed: true }
      }
    })
    const discard = discarder(deps(api))
    const out = await discard('r')
    expect(out).toContain(
      'could not be emptied, or its answer was lost: Other databases draw on processes of it.'
    )
    expect(out).toContain('Nothing is recorded')
    expect(seen.filter((s) => s.path === R && !(s.body as { check: boolean }).check)).toHaveLength(0)
    fail = false
    expect(await discard('r')).toMatch(/^Discarded\./)
    expect(seen.filter((s) => s.path === '/api/v1/model/empty')).toHaveLength(2)
  })

  it('does not empty again when only the record failed, nor after a failed study', async () => {
    let failRecord = true
    const { api, seen } = backend({
      [`POST ${R}`]: discardRoute({ failRecord: () => failRecord }),
      'POST /api/v1/study': () => {
        throw new Refusal(500, 'The study could not be written.')
      }
    })
    const discard = discarder(deps(api))
    expect(await discard('r')).toContain('is empty, but recording the discard failed')
    failRecord = false
    const out = await discard('r')
    expect(out).toMatch(/^Discarded\./)
    expect(out).toContain('filling in its study from the profile failed, so write the study yourself')
    expect(seen.filter((s) => s.path === '/api/v1/model/empty')).toHaveLength(1)
  })

  it('passes the refusal of a model that is no copy on to the worker, and does nothing', async () => {
    const { api, seen } = backend({
      [`POST ${R}`]: () => {
        throw new Refusal(409, "This task's model did not start as a copy.", 'discard_invalid')
      }
    })
    expect(await discarder(deps(api))('r')).toBe("This task's model did not start as a copy.")
    expect(seen).toHaveLength(1)
  })
})

describe('the discard_copy action', () => {
  const ctx = { activeDb: 'Bar model', api: vi.fn() } as unknown as ToolCtx
  const tool = (discard?: (reason: string) => Promise<string>) =>
    orchestrationTool({
      api: fakeBackend({}).api,
      taskId: 't-1',
      attemptId: 'a-1',
      rules: { rev: 1, rules: [], skills: [] },
      family: 'shampoo',
      knowledge: true,
      sharePrecedents: true,
      ...(discard ? { discardCopy: discard } : {})
    })

  it('is offered by name and needs the reason', async () => {
    const discard = vi.fn(async (r: string) => `done: ${r}`)
    const t = tool(discard)
    expect(t.spec.function.description).toContain(
      '- discard_copy {reason}: only when your model started as a copy'
    )
    expect(await t.run({ action: 'discard_copy' }, ctx)).toMatch(/needs the reason/)
    expect(discard).not.toHaveBeenCalled()
    expect(await t.run({ action: 'discard_copy', reason: ' Six of eight differ. ' }, ctx)).toBe(
      'done: Six of eight differ.'
    )
    expect(t.effectOf?.({ action: 'discard_copy' })).toBe('write')
  })

  it('refuses where the model did not start as a copy', async () => {
    expect(await tool().run({ action: 'discard_copy', reason: 'r' }, ctx)).toBe(
      'Your model did not start as a copy: there is no copy to discard.'
    )
  })
})

describe('the copy start in the briefing', () => {
  it('asks for the count before anything changes and calls discarding a legitimate start, not the only one', () => {
    const text = copyStartBlock('Bar model', start)
    expect(text).toContain('Before you change anything, decide whether the copy is a fitting start.')
    expect(text).toContain('If that is more than half, discarding the copy is a legitimate start')
    expect(text).toContain('orchestration discard_copy')
    expect(text).toContain('The layout alone (reference, manufacturing, packaging, phase tags) does not make')
  })
})
