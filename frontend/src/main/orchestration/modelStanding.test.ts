import { describe, expect, it } from 'vitest'

import { modelStandingReader, standingNote } from './modelStanding'
import { createToolSession, type ApiRaw } from '../ai/execute'

/**
 * Before the chat or an external agent changes a model a batch run built, it reads where the model stands: waiting
 * for review or accepted, any change marks it outdated. The note says so, and what to do: make a change the user
 * asked for and say what it did, ask before one they did not ask for. An outdated model is said once where the model
 * asks for it; with the mode off nothing is asked at all.
 */
const PORTFOLIO = { id: 'pf', name: 'Drugstore' }
const PRODUCT = { id: 'p1', name: 'Shampoo Repair' }
const ROUTE = '/api/v1/orchestration/model?'

function binding(state: string, reason: string | null = null): Parameters<typeof standingNote>[0] {
  return { state, stale_reason: reason, portfolio: PORTFOLIO, product: PRODUCT }
}

/** A backend that answers the standing route with `reply` and records what was asked. */
function backend(reply: () => { status: number; body: unknown }): {
  apiRaw: ApiRaw
  calls: Array<{ path: string; headers?: Record<string, string> }>
} {
  const calls: Array<{ path: string; headers?: Record<string, string> }> = []
  return {
    calls,
    apiRaw: async (_method, path, _body, headers) => {
      calls.push({ path, headers })
      if (path.startsWith(ROUTE)) return reply()
      if (path === '/api/v1/databases') return { status: 200, body: [] }
      return { status: 404, body: { detail: 'not found' } }
    }
  }
}

describe('what the model reads about a model of a portfolio', () => {
  it('an accepted model: a change marks it outdated, made when asked for and said, asked before otherwise', () => {
    expect(standingNote(binding('accepted'))).toEqual({
      atStake: true,
      note:
        'A batch run of the orchestration mode built this model for the product “Shampoo Repair”, and it is ' +
        'accepted in portfolio “Drugstore”. Any change to it marks it outdated, and it counts as accepted again ' +
        'only once the person has brought it back to review on the Orchestration page and accepted it there; no ' +
        'tool of yours does that. Make a change the user asks for, then tell them it marked the model outdated; ' +
        'ask the user before a change they did not ask for.'
    })
  })

  it('a model waiting for review: a change takes it out of that review', () => {
    const s = standingNote(binding('needs_review'))
    expect(s?.atStake).toBe(true)
    expect(s?.note).toContain(
      'it waits for review in portfolio “Drugstore”. Any change to it marks it outdated'
    )
    expect(s?.note).toContain(
      'takes it out of that review; only the person brings it back, on the Orchestration page, and no tool of ' +
        'yours does that.'
    )
    expect(s?.note).toContain('ask the user before a change they did not ask for')
  })

  it('an outdated model: why, and that a further change costs nothing more', () => {
    const why = 'Changed outside a run: Set amount of ‘filling’ in ‘bottle’ to 0.07 kilogram (was 0.05).'
    const s = standingNote(binding('stale', why))
    expect(s?.atStake).toBe(false)
    expect(s?.note).toContain(
      'it is outdated in portfolio “Drugstore” (Changed outside a run: Set amount of ‘filling’ in ‘bottle’ to ' +
        '0.07 kilogram (was 0.05)). Only the person brings it back to review, on the Orchestration page; no tool ' +
        'of yours does that, and a further change does not alter it.'
    )
    // No instruction to ask first: nothing is at stake any more.
    expect(s?.note).not.toMatch(/ask the user/)
  })

  it('a model being built says nothing, and a product without a name is left unnamed', () => {
    expect(standingNote(binding('incomplete'))).toBeNull()
    const s = standingNote({ ...binding('accepted'), product: { name: null } })
    expect(s?.note).toMatch(/^A batch run of the orchestration mode built this model, and it is accepted/)
  })
})

describe('reading it', () => {
  it('asks for the model by name, and only with the mode switched on', async () => {
    let on = false
    const b = backend(() => ({ status: 200, body: { model: binding('accepted') } }))
    const read = modelStandingReader(() => on)
    // Not asked is not "nothing to tell": a session must not take it for an answer.
    expect(await read(b.apiRaw, 'Shampoo & Co / 250 ml')).toBeUndefined()
    expect(b.calls).toEqual([])
    on = true
    expect((await read(b.apiRaw, 'Shampoo & Co / 250 ml'))?.atStake).toBe(true)
    expect(b.calls.map((c) => c.path)).toEqual([
      '/api/v1/orchestration/model?database=Shampoo+%26+Co+%2F+250+ml'
    ])
  })

  it('names the model the backend answered for: the one asked about, or the holder of an input', async () => {
    const read = modelStandingReader(() => true)
    const b = backend(() => ({
      status: 200,
      body: { database: 'Shampoo Repair', model: binding('accepted') }
    }))
    expect((await read(b.apiRaw, 'Shampoo Repair'))?.database).toBe('Shampoo Repair')
    expect((await read(b.apiRaw, { uid: 'fill 1' }))?.database).toBe('Shampoo Repair')
    expect(b.calls.map((c) => c.path)).toEqual([
      '/api/v1/orchestration/model?database=Shampoo+Repair',
      '/api/v1/orchestration/model?uid=fill+1'
    ])
    // An input no model holds reaches none: nothing to tell.
    const none = backend(() => ({ status: 200, body: { database: null, model: null } }))
    expect(await read(none.apiRaw, { uid: 'gone' })).toBeNull()
    expect(await read(none.apiRaw, { uid: '' })).toBeUndefined()
  })

  it('a model no run built tells nothing; a refused read, a backend that is down and no model are no answer', async () => {
    const read = modelStandingReader(() => true)
    expect(await read(backend(() => ({ status: 200, body: { model: null } })).apiRaw, 'Shampoo')).toBeNull()
    for (const reply of [
      () => ({ status: 409, body: { error: { message: 'busy' } } }),
      () => ({ status: 200, body: null }),
      () => ({ status: 200, body: {} }),
      () => {
        throw new Error('backend down')
      }
    ])
      expect(await read(backend(reply).apiRaw, 'Shampoo')).toBeUndefined()
    expect(await read(backend(() => ({ status: 200, body: { model: null } })).apiRaw, '')).toBeUndefined()
  })
})

describe('where a session says it', () => {
  function session(
    state: string | null
  ): ReturnType<typeof createToolSession> & { b: ReturnType<typeof backend> } {
    const b = backend(() => ({ status: 200, body: { model: state ? binding(state) : null } }))
    const s = createToolSession({
      apiRaw: b.apiRaw,
      headers: () => ({ 'X-Prism-Turn': 't-1', 'X-Prism-Project': 'proj-A' }),
      ui: async (name, args) => (name === 'open_model' ? { ok: true, opened: args.database } : {}),
      activeDb: 'Shampoo',
      external: true,
      modelStanding: modelStandingReader(() => true)
    })
    return Object.assign(s, { b })
  }

  it('get_current_model names it, read with the session’s own headers', async () => {
    const s = session('accepted')
    const oc = await s.run('get_current_model', {})
    expect(oc.ok).toBe(true)
    const body = JSON.parse(oc.ok ? oc.result : '{}')
    expect(body.active_model).toBe('Shampoo')
    expect(body.standing).toContain('accepted in portfolio “Drugstore”')
    // The session's project travels with the read: after a workspace switch the backend refuses it.
    expect(s.b.calls.find((c) => c.path.startsWith(ROUTE))?.headers).toMatchObject({
      'X-Prism-Project': 'proj-A'
    })
  })

  it('opening another model says it for the model the session arrives at', async () => {
    const s = session('needs_review')
    const oc = await s.run('canvas_view', { action: 'open_model', database: 'Soap' })
    expect(oc.ok).toBe(true)
    const body = JSON.parse(oc.ok ? oc.result : '{}')
    expect(body).toMatchObject({ ok: true, opened: 'Soap' })
    expect(body.standing).toContain('waits for review in portfolio “Drugstore”')
    expect(s.b.calls.map((c) => c.path)).toContain('/api/v1/orchestration/model?database=Soap')
  })

  it('a model no run built adds nothing to either answer', async () => {
    const s = session(null)
    const cur = await s.run('get_current_model', {})
    expect(JSON.parse(cur.ok ? cur.result : '{}')).not.toHaveProperty('standing')
    const opened = await s.run('canvas_view', { action: 'open_model', database: 'Soap' })
    expect(JSON.parse(opened.ok ? opened.result : '{}')).not.toHaveProperty('standing')
  })
})
