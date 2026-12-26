import { describe, expect, it } from 'vitest'

import type { ToolCtx } from '../ai/tools/context'
import { TOOL_BY_NAME } from '../ai/tools/index'
import { batchPolicy } from './batchPolicy'
import { splitReview, writtenEntries } from './reviewKnowledge'
import type { Profile } from './runRecords'
import type { ToolDeps } from './tool'

/**
 * A pilot's reviewer is also asked about the knowledge entries the pilot wrote, apart from the model: the recorded
 * review is the model's alone, the pilot reads the objections beside it, and what stands is on record from the review on.
 */
const PROFILE: Profile = { boundary: 'cradle-to-gate', electricity: 'grid mix' }
// The tags of that profile: S1 boundary, S2 electricity, S3 sources, S4 distribution.
const ENTRY = { id: 'K-0009', version: 1, topic: 'Structure', statement: 'Add 300 km by lorry.' }
const REVIEW = '## Blocking\n[F1] The lorry leg is outside the boundary.'
const OBJECTS = `${REVIEW}\n\nKNOWLEDGE ENTRIES\n[K-0009] breaks [S4]: "Add 300 km by lorry."`

describe('splitReview', () => {
  it('takes the entries off, whatever markup the reviewer put on the lines', () => {
    for (const text of [
      OBJECTS,
      `${REVIEW}\n\n---\n\n## Knowledge entries:\n- **[K-0009] breaks [S4]:** “Add 300 km by lorry.”`,
      `${REVIEW}\n**KNOWLEDGE ENTRIES**\n\n[K-0009] breaks [S4]: Add 300 km by lorry.\n`
    ])
      expect(splitReview(text)).toEqual({
        review: REVIEW,
        entries: [{ id: 'K-0009', tag: 'S4', words: 'Add 300 km by lorry.' }],
        reviewDone: true,
        answered: true
      })
    expect(splitReview(`${REVIEW}\n\nKNOWLEDGE ENTRIES\nnone`)).toEqual({
      review: REVIEW,
      entries: [],
      reviewDone: true,
      answered: true
    })
  })

  it('leaves a review without the heading as it is, and keeps a finding written below it', () => {
    const cut = `${REVIEW}\nThe knowledge entries are fine.`
    expect(splitReview(cut)).toEqual({ review: cut, entries: [], reviewDone: false, answered: false })
    expect(splitReview(`${OBJECTS}\n[F2] No losses.`)).toMatchObject({
      review: expect.stringContaining('[F2] No losses.'),
      reviewDone: false,
      answered: false
    })
  })
})

describe('writtenEntries', () => {
  it('asks nothing about a pilot that wrote no entry', () => {
    expect(writtenEntries([])).toBe('')
    expect(writtenEntries([ENTRY])).toContain('K-0009 (v1) Structure: Add 300 km by lorry.')
  })
})

/** A pilot's review and finish through the real tools, on a stand-in backend. */
function pilot(
  answer: string,
  over: { entries?: unknown[]; pilot?: boolean; deps?: Partial<ToolDeps> } = {}
) {
  const world = {
    entries: (over.entries ?? [ENTRY]) as Array<Record<string, unknown>>,
    answer,
    dossiers: [] as string[],
    logged: [] as Array<Record<string, unknown>>,
    finished: [] as Array<Record<string, unknown>>,
    /** The lists of objections on record, oldest first. */
    recorded: [] as unknown[][],
    partial: false,
    fail: false
  }
  const orc = async (method: string, path: string, body?: unknown) => {
    if (path.endsWith('/written-knowledge'))
      return world.fail ? { status: 500, body: {} } : { status: 200, body: { entries: world.entries } }
    if (path.endsWith('/attempts/a/entry-objections')) {
      world.recorded.push(structuredClone((body as { objections: unknown[] }).objections))
      return { status: 200, body: {} }
    }
    if (method === 'POST' && path.endsWith('/finish')) {
      world.finished.push(body as Record<string, unknown>)
      return { status: 200, body: { recorded: true, status: 'done' } }
    }
    return { status: 200, body: {} }
  }
  const deps = {
    api: orc,
    taskId: 't',
    attemptId: 'a',
    rules: { rules: [], skills: [] },
    family: null,
    knowledge: true,
    sharePrecedents: false,
    ...over.deps
  } as unknown as ToolDeps
  const policy = batchPolicy(deps, PROFILE, over.pilot ?? true)
  const ctx = {
    api: async (method: string, path: string, body?: unknown) => {
      if (method === 'POST' && path === '/api/v1/provenance/review') {
        world.logged.push(body as Record<string, unknown>)
        return { id: 'r1' }
      }
      if (path.startsWith('/api/v1/model/activities')) return []
      return {}
    },
    ui: async () => ({}),
    activeDb: 'm',
    interaction: 'unattended',
    scored: new Map(),
    inspected: new Set<string>(),
    reviewFrame: policy.reviewFrame,
    reviewAside: policy.reviewAside,
    review: async (o: { dossier: string }) => {
      world.dossiers.push(o.dossier)
      return {
        text: world.answer,
        outcome: 'ok',
        partial: world.partial,
        reasoning_chars: 0,
        attempts: 1,
        ms: 1
      }
    }
  } as unknown as ToolCtx
  const review = async () =>
    JSON.parse((await TOOL_BY_NAME.review_model.run({}, ctx)) as string) as Record<string, string>
  const finish = async (more: Record<string, unknown> = {}) =>
    policy.tools!.orchestration.run(
      { action: 'finish', status: 'done', summary: 's', self_score: 70, self_reason: 'r', ...more },
      ctx
    )
  return { world, policy, review, finish }
}

describe('a pilot whose entry breaks a setting', () => {
  it('records the review of the model alone and hands the objection over beside it', async () => {
    const { world, review } = pilot(OBJECTS)
    const out = await review()
    expect(world.dossiers[0].trimEnd().endsWith(writtenEntries([ENTRY]))).toBe(true)
    expect(world.logged[0].review).toBe(REVIEW)
    expect(out.review).toBe(REVIEW)
    expect(out.apart_from_the_review).toContain('K-0009 (v1) breaks "Distribution": "Add 300 km by lorry."')
  })

  it('is asked once at its finish, and the run goes on without an answer', async () => {
    const { world, review, finish } = pilot(OBJECTS)
    await review()
    expect(await finish()).toContain('K-0009 (v1)')
    expect(world.finished).toEqual([])
    expect(await finish()).toMatchObject({ terminal: true })
    expect(world.recorded.at(-1)).toEqual([
      { id: 'K-0009', version: 1, setting: 'Distribution', words: 'Add 300 km by lorry.', reason: '' }
    ])
  })

  it('finishes straight away once the entry is corrected, or left with a reason', async () => {
    const corrected = pilot(OBJECTS)
    await corrected.review()
    corrected.world.entries = [{ ...ENTRY, version: 2 }]
    expect(await corrected.finish()).toMatchObject({ terminal: true })
    expect(corrected.world.recorded.at(-1)).toMatchObject([{ version: 1, reason: '' }])

    const kept = pilot(OBJECTS)
    await kept.review()
    expect(
      await kept.finish({ kept_entries: [{ id: 'k-0009', reason: 'Inbound, not distribution.' }] })
    ).toMatchObject({
      terminal: true
    })
    expect(kept.world.recorded.at(-1)).toMatchObject([{ reason: 'Inbound, not distribution.' }])
  })

  it('follows the last review of a version, and keeps the objection to an earlier one on record', async () => {
    const again = pilot(OBJECTS)
    await again.review()
    again.world.answer = `${REVIEW}\n\nKNOWLEDGE ENTRIES\nnone`
    await again.review()
    await again.finish()
    expect(again.world.recorded.at(-1)).toEqual([])

    const corrected = pilot(OBJECTS)
    await corrected.review()
    corrected.world.entries = [{ ...ENTRY, version: 2 }]
    corrected.world.answer = `${REVIEW}\n\nKNOWLEDGE ENTRIES\nnone`
    await corrected.review()
    await corrected.finish()
    expect(corrected.world.recorded.at(-1)).toMatchObject([{ id: 'K-0009', version: 1 }])
  })

  it('counts the review of the model as whole when only the answer about the entries was cut short', async () => {
    const { world, review } = pilot(`${REVIEW}\n\nKNOWLEDGE ENTRIES\n[K-0009] bre`)
    world.partial = true
    expect(await review()).not.toHaveProperty('cut_off')
    expect(world.logged[0]).not.toHaveProperty('partial')
    world.answer = REVIEW
    expect(await review()).toHaveProperty('cut_off')
    expect(world.logged[1].partial).toBe(true)
  })

  it('keeps an objection when a later review says nothing readable about the entries', async () => {
    const { world, review } = pilot(OBJECTS)
    await review()
    for (const answer of [REVIEW, `${REVIEW}\n\nKNOWLEDGE ENTRIES\nK-0009 looks odd`]) {
      world.answer = answer
      await review()
      expect(world.recorded.at(-1)).toMatchObject([{ id: 'K-0009', version: 1 }])
    }
  })

  it('takes up in a new attempt what the one before left without an answer', async () => {
    const objection = { version: 1, setting: 'Distribution', words: 'Add 300 km.', reason: '', open: true }
    const { world, finish } = pilot(REVIEW, { entries: [{ ...ENTRY, objection }] })
    expect(await finish()).toContain('K-0009 (v1) breaks "Distribution"')
    expect(await finish({ kept_entries: [{ id: 'K-0009', reason: 'Inbound.' }] })).toMatchObject({
      terminal: true
    })
    expect(world.recorded.at(-1)).toMatchObject([{ id: 'K-0009', reason: 'Inbound.' }])
  })

  it('drops an objection to an entry it did not write or a setting the run does not have', async () => {
    const { review } = pilot(
      `${REVIEW}\n\nKNOWLEDGE ENTRIES\n[K-0001] breaks [S4]: "x"\n[K-0009] breaks [S99]: "y"`
    )
    expect(await review()).not.toHaveProperty('apart_from_the_review')
  })

  it('never costs the review or the finish when the entries cannot be read', async () => {
    const unread = pilot(REVIEW)
    unread.world.fail = true
    expect((await unread.review()).review).toBe(REVIEW)
    expect(unread.world.dossiers[0]).not.toContain('KNOWLEDGE ENTRIES')

    const lost = pilot(OBJECTS)
    await lost.review()
    lost.world.fail = true
    expect(await lost.finish()).toMatchObject({ terminal: true })
  })
})

it('asks only about a pilot that may write into the knowledge base', () => {
  expect(pilot(REVIEW).policy.reviewAside).toBeDefined()
  expect(pilot(REVIEW, { pilot: false }).policy.reviewAside).toBeUndefined()
  expect(pilot(REVIEW, { deps: { knowledge: false } }).policy.reviewAside).toBeUndefined()
  expect(pilot(REVIEW, { deps: { recheck: [] } }).policy.reviewAside).toBeUndefined()
})
