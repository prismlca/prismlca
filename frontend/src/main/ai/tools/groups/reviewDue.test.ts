import { describe, expect, it } from 'vitest'
import type { ToolCtx } from '../context'
import { TOOL_BY_NAME } from '../index'
import { createToolSession } from '../../execute'
import { REVIEW_DUE_MIN_CHANGES, reviewDueText, withReviewDue } from './reviewDue'

// What counts as a structural change, and whose, is the backend's (engine/review_lag.py, tests/test_review_lag.py);
// here: when the chat says a review is due, and what it says.

const DB = 'Shampoo'
const LAG = '/api/v1/provenance/review/lag'
const HEALTH = {
  database: DB,
  activities: 7,
  ok: true,
  summary: { error: 0, warning: 0, info: 1 },
  findings: []
}

const reviewer = async () => ({ text: '', outcome: 'ok' as const, reasoning_chars: 0, attempts: 1, ms: 1 })

/** A backend with a review lag and a health check; records every path asked for. */
function backend(opts: { lag?: unknown; health?: unknown; fail?: boolean } = {}) {
  const paths: string[] = []
  const ctx: ToolCtx = {
    api: async (_method: string, path: string) => {
      paths.push(path)
      if (opts.fail) throw new Error('backend unreachable')
      if (path.startsWith(LAG))
        return 'lag' in opts ? opts.lag : { reviews: 0, latest: null, structural_changes: 0 }
      if (path.startsWith('/api/v1/model/health')) return opts.health ?? HEALTH
      throw new Error(`unexpected ${path}`)
    },
    ui: async () => ({}),
    activeDb: DB,
    review: reviewer
  }
  return { ctx, paths }
}

const unreviewed = (n: number) => ({ reviews: 0, latest: null, structural_changes: n })
const reviewed = (n: number) => ({ reviews: 2, latest: '2026-11-20T18:00:00Z', structural_changes: n })

describe('withReviewDue', () => {
  it('says a review is due when none is on record and the assistant built the model', async () => {
    const { ctx } = backend({ lag: unreviewed(REVIEW_DUE_MIN_CHANGES) })
    const out = (await withReviewDue(ctx, DB, HEALTH)) as Record<string, unknown>
    expect(out.review_due).toBe(reviewDueText(7, REVIEW_DUE_MIN_CHANGES, null))
    expect(out.review_due).toMatch(
      /^No review by the reviewer is on record for this model, and it now has 7 processes after 12 structural/
    )
    // read before the findings: right after the summary
    expect(Object.keys(out)).toEqual(['database', 'activities', 'ok', 'summary', 'review_due', 'findings'])
  })

  it('says the latest review is outgrown when the model was restructured since', async () => {
    const { ctx } = backend({ lag: reviewed(15) })
    const out = (await withReviewDue(ctx, DB, HEALTH)) as Record<string, unknown>
    expect(out.review_due).toBe(reviewDueText(7, 15, '2026-11-20'))
    expect(out.review_due).toMatch(/since its latest review \(2026-11-20\)\. Call review_model again/)
  })

  it('says nothing below the threshold — a short build, or the fixes after a review', async () => {
    for (const lag of [unreviewed(REVIEW_DUE_MIN_CHANGES - 1), reviewed(6), reviewed(0)]) {
      const { ctx } = backend({ lag })
      expect(await withReviewDue(ctx, DB, HEALTH)).toBe(HEALTH)
    }
  })

  it('asks nothing for a model of one or two processes', async () => {
    const { ctx, paths } = backend({ lag: unreviewed(40) })
    const small = { ...HEALTH, activities: 2 }
    expect(await withReviewDue(ctx, DB, small)).toBe(small)
    expect(paths).toEqual([])
  })

  it('stays silent where no reviewer is offered: an MCP session, or the tool switched off', async () => {
    const mcp = backend({ lag: unreviewed(40) })
    expect(await withReviewDue({ ...mcp.ctx, external: true }, DB, HEALTH)).toBe(HEALTH)
    const off = backend({ lag: unreviewed(40) })
    expect(await withReviewDue({ ...off.ctx, review: undefined }, DB, HEALTH)).toBe(HEALTH)
    expect([...mcp.paths, ...off.paths]).toEqual([])
  })

  it('never costs the health check when the lag cannot be read or makes no sense', async () => {
    expect(await withReviewDue(backend({ fail: true }).ctx, DB, HEALTH)).toBe(HEALTH)
    expect(await withReviewDue(backend({ lag: { error: 'x' } }).ctx, DB, HEALTH)).toBe(HEALTH)
    expect(await withReviewDue(backend({ lag: null }).ctx, DB, HEALTH)).toBe(HEALTH)
    const notHealth = { error: 'No model' }
    expect(await withReviewDue(backend({ lag: unreviewed(40) }).ctx, DB, notHealth)).toBe(notHealth)
  })

  it('asks the backend for the lag of this model by its name', async () => {
    const { ctx, paths } = backend()
    await withReviewDue(ctx, 'Shampoo 250 ml', { ...HEALTH, database: 'Shampoo 250 ml' })
    expect(paths).toEqual([`${LAG}?database=Shampoo%20250%20ml`])
  })
})

describe('check_model_health in the chat', () => {
  it('carries review_due in its answer', async () => {
    const { ctx } = backend({ lag: unreviewed(20) })
    const out = JSON.parse((await TOOL_BY_NAME.check_model_health.run({}, ctx)) as string)
    expect(out.review_due).toMatch(/Call review_model with code and method before you present its results/)
  })

  it('has no reviewer in a session whose user switched review_model off', () => {
    const base = {
      apiRaw: async () => ({ status: 200, body: {} }),
      headers: () => ({}),
      ui: async () => ({}),
      activeDb: DB
    }
    expect(createToolSession({ ...base, review: reviewer }).ctx.review).toBe(reviewer)
    expect(
      createToolSession({ ...base, review: reviewer, disabledTools: ['review_model'] }).ctx.review
    ).toBeUndefined()
  })
})
