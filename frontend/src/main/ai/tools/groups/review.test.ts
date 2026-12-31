import { describe, expect, it } from 'vitest'
import type { ToolCtx } from '../context'
import { TOOL_BY_NAME } from '../index'

const FP = 'f'.repeat(64)

/**
 * One review of model "shelf". `fingerprint` and `log` are what those two backend calls do: answer, or
 * throw. Every call is recorded in order, with its body.
 */
async function review(opts: {
  interaction?: ToolCtx['interaction']
  fingerprint?: unknown
  log?: unknown
  args?: Record<string, unknown>
  /** What the contribution tree answers; default nothing. */
  hotspots?: unknown
}): Promise<{ out: any; calls: Array<{ method: string; path: string; body: any }> }> {
  const calls: Array<{ method: string; path: string; body: any }> = []
  const answer = (v: unknown): unknown => {
    if (v instanceof Error) throw v
    return v
  }
  const ctx: ToolCtx = {
    api: async (method, path, body) => {
      calls.push({ method, path, body })
      if (path === '/api/v1/model/fingerprint')
        return answer(opts.fingerprint ?? { schema: 1, model: FP, methods: null, fingerprint: FP, parts: {} })
      if (method === 'POST' && path === '/api/v1/provenance/review') return answer(opts.log ?? { id: 'r1' })
      if (path.startsWith('/api/v1/study')) return { goal: 'a shelf' }
      if (path === '/api/v1/calc/contribution') return opts.hotspots ?? {}
      return {}
    },
    ui: async () => ({}),
    activeDb: 'shelf',
    interaction: opts.interaction,
    review: async () => ({ text: '[F1] The lid.', outcome: 'ok', reasoning_chars: 0, attempts: 1, ms: 1 })
  }
  const out = JSON.parse((await TOOL_BY_NAME.review_model.run(opts.args ?? {}, ctx)) as string)
  return { out, calls }
}

const logPost = (calls: Array<{ path: string; body: any }>): any =>
  calls.find((c) => c.path === '/api/v1/provenance/review')?.body

describe('review_model leaves evidence a gate can trust', () => {
  it('hashes the model state before it reads any part of the dossier, and logs the hash with the review', async () => {
    const { out, calls } = await review({})
    expect(calls[0]).toEqual({
      method: 'POST',
      path: '/api/v1/model/fingerprint',
      body: { database: 'shelf' }
    })
    expect(calls.slice(1).some((c) => c.path.startsWith('/api/v1/model/activities/'))).toBe(true)
    const body = logPost(calls)
    expect(body).toMatchObject({ model_fingerprint: FP, fp_schema: 1 })
    // Without code and method there is no hotspot analysis: a gap, so the dossier was not whole.
    expect(body.complete).toBe(false)
    expect(body.gaps.join(' ')).toMatch(/hotspots: not analysed/)
    expect(out.review_id).toBe('r1')
  })

  it('calls the dossier complete when no part is missing or cut', async () => {
    const { calls } = await review({ args: { code: 'p1', method: ['IPCC 2021', 'GWP100'] } })
    expect(logPost(calls)).toMatchObject({ gaps: [], cuts: [], complete: true })
  })

  it('names a part shortened to fit, without calling the dossier incomplete', async () => {
    // A second review of the same model would shorten it alike, so a check that asked for one would
    // ask in vain.
    const ch = Array.from({ length: 400 }, (_, i) => ({
      db: 'ecoinvent',
      n: `dataset ${i} ${'long name '.repeat(9)}`,
      imp: 0.5,
      x: `u${i}`
    }))
    const { out, calls } = await review({
      args: { code: 'p1', method: ['IPCC 2021', 'GWP100'] },
      hotspots: { meta: { total: 200 }, tree: { db: 'shelf', n: 'shelf', imp: 200, ch } }
    })
    expect(logPost(calls)).toMatchObject({ gaps: [], complete: true })
    const cuts = logPost(calls).cuts
    expect(cuts[0]).toMatch(
      /^hotspots: \d+ of 400 inputs left out for length, each at most 0\.3 % of the result$/
    )
    // The model reading the answer still learns that it was cut.
    expect(out.gaps).toEqual(cuts)
  })

  it('still reviews when the hash cannot be had, and the log entry carries none', async () => {
    for (const fingerprint of [new Error('HTTP 404'), { schema: 1 }]) {
      const { out, calls } = await review({ fingerprint })
      expect(out.review).toBe('[F1] The lid.')
      expect(logPost(calls)).not.toHaveProperty('model_fingerprint')
    }
  })

  it('an unattended run whose review was not recorded gets an error', async () => {
    const thrown = await review({ interaction: 'unattended', log: new Error('HTTP 500') })
    expect(thrown.out.error).toMatch(/could not be recorded in the model's review log \(HTTP 500\)/)
    expect(thrown.out.error).toMatch(/Call review_model again/)
    expect(thrown.out).not.toHaveProperty('review')
    const refused = await review({ interaction: 'unattended', log: { error: 'empty review' } })
    expect(refused.out.error).toMatch(/\(empty review\)/)
    // Recorded: the unattended run gets the review like a chat does.
    expect((await review({ interaction: 'unattended' })).out.review_id).toBe('r1')
  })

  it('a chat whose review was not recorded still gets the review', async () => {
    const { out } = await review({ interaction: 'chat', log: new Error('HTTP 500') })
    expect(out.error).toBeUndefined()
    expect(out.review).toBe('[F1] The lid.')
    expect(out.review_id).toBeUndefined()
  })
})
