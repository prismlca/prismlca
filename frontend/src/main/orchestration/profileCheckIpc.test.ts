import { beforeEach, describe, expect, it, vi } from 'vitest'

/**
 * The profile check as the page reaches it — registered against a fake ipcMain, the model replaced by a
 * fake. Under test: nothing reaches the backend or a provider while the mode is off, the estimate names
 * the model a run's reviews use, the check hands over the stored profile and the portfolio's own rules
 * and answers for the revision it read, and a failure is said instead of shown as "nothing found".
 */
type Handler = (...args: unknown[]) => unknown
const handlers = new Map<string, Handler>()

vi.mock('electron', () => ({
  ipcMain: { handle: (channel: string, fn: Handler) => handlers.set(channel, fn) }
}))
const stored = { orchestrationEnabled: true, reviewModel: '' }
vi.mock('../settings', () => ({ getSettings: () => stored }))
vi.mock('../ai/usage', () => ({ recordUsage: () => {} }))
vi.mock('../ai/models', () => ({ getModels: () => [{ id: 'review/model', label: 'Review Model' }] }))
vi.mock('../ai/critic', () => ({ reviewerModel: (chosen?: string) => chosen || 'default/review' }))
vi.mock('../ipc/shared', () => ({ modelForActive: (id?: string) => id ?? '' }))
const price: { value: { input: number; output: number } | null } = { value: { input: 2, output: 10 } }
let priced = 0
vi.mock('./pricing', async (importActual) => ({
  ...(await importActual<typeof import('./pricing')>()),
  priceOf: async () => {
    priced += 1
    return price.value
  }
}))

const asked: Array<{ profile: unknown; rules: unknown; model: string }> = []
const answer: { points: unknown; fail?: Error; during?: () => void } = { points: [] }
vi.mock('./profileCheck', async (importActual) => {
  const actual = await importActual<typeof import('./profileCheck')>()
  return {
    ...actual,
    checkProfile: async (profile: unknown, rules: unknown, opts: { model: string }) => {
      asked.push({ profile, rules, model: opts.model })
      answer.during?.()
      if (answer.fail) throw answer.fail
      return answer.points
    }
  }
})

import { estimateCheckTokens, profileCheckMessage } from './profileCheck'
import { registerProfileCheckIpc } from './profileCheckIpc'
import { OFF, orchestrationSwitched } from './runs'

const PROFILE = { purpose: 'Screening', boundary: 'cradle-to-gate', roles: { review: 'review/model' } }
const RULES = [{ id: 'R1', text: 'Packaging always has its own process.' }]
const calls: string[] = []
const pins: string[] = []
const backend: { profileStatus: number; rulesStatus: number; review?: string; workspace: string } = {
  workspace: 'Main ws',
  profileStatus: 200,
  rulesStatus: 200,
  review: 'review/model'
}
/** Runs while the settings are being read. */
const onRead: { fn?: () => void } = {}
const deps = {
  apiRequest: async (method: string, path: string, _body?: unknown, extra?: Record<string, string>) => {
    if (path === '/api/v1/system/info')
      return {
        status: 200,
        body: { current_project: backend.workspace ? { name: backend.workspace } : null }
      }
    calls.push(`${method} ${path}`)
    if (path.endsWith('/rules')) onRead.fn?.()
    pins.push(extra?.['X-Prism-Project'] ?? '')
    if (path.endsWith('/profile'))
      return {
        status: backend.profileStatus,
        body: { rev: 4, body: { ...PROFILE, roles: { review: backend.review } } }
      }
    if (path.endsWith('/rules'))
      return { status: backend.rulesStatus, body: { rev: 2, rules: RULES, skills: [] } }
    return { status: 404, body: null }
  }
} as unknown as Parameters<typeof registerProfileCheckIpc>[0]

const estimate = (): Promise<any> =>
  Promise.resolve(handlers.get('orchestration:profile-check:estimate')!(null, 'pf 1'))
const check = (): Promise<any> => Promise.resolve(handlers.get('orchestration:profile-check')!(null, 'pf 1'))

beforeEach(() => {
  handlers.clear()
  calls.length = 0
  pins.length = 0
  priced = 0
  onRead.fn = undefined
  backend.workspace = 'Main ws'
  asked.length = 0
  stored.orchestrationEnabled = true
  backend.profileStatus = 200
  backend.rulesStatus = 200
  backend.review = 'review/model'
  stored.reviewModel = ''
  price.value = { input: 2, output: 10 }
  answer.points = []
  answer.fail = undefined
  answer.during = undefined
  registerProfileCheckIpc(deps)
})

describe('while the mode is off', () => {
  it('neither call reaches the backend or a model', async () => {
    stored.orchestrationEnabled = false
    expect((await estimate()).error).toBe(OFF)
    expect((await check()).error).toBe(OFF)
    expect(calls).toEqual([])
    expect(asked).toEqual([])
  })
})

describe('the estimate', () => {
  it('names the profile’s review model and prices the text that would go out', async () => {
    const e = await estimate()
    const tokens = estimateCheckTokens(profileCheckMessage(PROFILE, RULES))
    expect(e.model).toBe('review/model')
    expect([e.workspace, e.rev, e.rulesRev]).toEqual(['Main ws', 4, 2])
    // Both reads name the workspace that was active when they began.
    expect(pins).toEqual(['Main%20ws', 'Main%20ws'])
    expect(e.modelLabel).toBe('Review Model')
    expect(e.usd.low).toBeCloseTo((tokens.input.low * 2 + tokens.output.low * 10) / 1_000_000, 9)
    expect(e.usd.high).toBeCloseTo((tokens.input.high * 2 + tokens.output.high * 10) / 1_000_000, 9)
    expect(calls).toEqual([
      'GET /api/v1/orchestration/portfolios/pf%201/profile',
      'GET /api/v1/orchestration/portfolios/pf%201/rules'
    ])
    expect(asked).toEqual([])
  })

  it('gives no figure for a model whose price is not known here', async () => {
    price.value = null
    const e = await estimate()
    expect(e.usd).toBeNull()
    expect(e.modelLabel).toBe('Review Model')
  })

  it('says why when the profile cannot be read', async () => {
    backend.profileStatus = 500
    expect((await estimate()).error).toBe('Could not read the profile (HTTP 500).')
  })

  it('falls back as a run’s reviews do: the review model of Settings, then the provider’s default', async () => {
    backend.review = undefined
    stored.reviewModel = 'settings/review'
    expect((await estimate()).model).toBe('settings/review')
    stored.reviewModel = ''
    expect((await estimate()).model).toBe('default/review')
  })
})

describe('the check', () => {
  it('hands the stored profile and the portfolio’s own rules to the review model, and answers for that revision', async () => {
    answer.points = [{ settings: ['Goal'], problem: 'does not fit', waysOut: [] }]
    const r = await check()
    expect(asked).toEqual([{ profile: PROFILE, rules: RULES, model: 'review/model' }])
    expect(r).toEqual({
      workspace: 'Main ws',
      rev: 4,
      rulesRev: 2,
      modelLabel: 'Review Model',
      points: answer.points
    })
  })

  it('an empty list is the answer that the settings fit', async () => {
    expect(await check()).toEqual({
      workspace: 'Main ws',
      rev: 4,
      rulesRev: 2,
      modelLabel: 'Review Model',
      points: []
    })
  })

  it('a reply that is no list is an error, not "nothing found"', async () => {
    answer.points = null
    const r = await check()
    expect(r.points).toEqual([])
    expect(r.error).toBe('The model did not answer in the form asked for. Check again.')
  })

  it('without the fixed rules nothing is asked: a check of half the settings would call them fitting', async () => {
    backend.rulesStatus = 500
    expect((await check()).error).toBe('Could not read the fixed rules (HTTP 500).')
    expect((await estimate()).error).toBe('Could not read the fixed rules (HTTP 500).')
    expect(asked).toEqual([])
  })

  it('without knowing the workspace nothing is read or asked', async () => {
    backend.workspace = ''
    expect((await check()).error).toMatch(/active workspace could not be read/)
    expect(calls).toEqual([])
    expect(asked).toEqual([])
  })

  it('says what the provider said when the request fails', async () => {
    answer.fail = new Error('No API key for this provider.')
    expect((await check()).error).toBe('No API key for this provider.')
  })

  it('switched off while the request is out: the answer is that the mode is off', async () => {
    answer.during = () => {
      stored.orchestrationEnabled = false
      orchestrationSwitched(false)
    }
    answer.fail = new Error('aborted')
    expect((await check()).error).toBe(OFF)
  })

  it('switched off while the model wrote, and the stream handed back what it had: still no answer', async () => {
    answer.during = () => {
      stored.orchestrationEnabled = false
      orchestrationSwitched(false)
    }
    answer.points = [{ settings: ['Purpose'], problem: 'half a list', waysOut: [] }]
    const r = await check()
    expect(r.error).toBe(OFF)
    expect(r.points).toEqual([])
  })

  it('switched off while the profile was read: no price is asked for', async () => {
    onRead.fn = () => {
      stored.orchestrationEnabled = false
    }
    expect((await estimate()).error).toBe(OFF)
    expect(priced).toBe(0)
  })
})
