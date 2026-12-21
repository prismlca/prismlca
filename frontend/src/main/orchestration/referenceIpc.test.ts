/**
 * A literature research started from Results names the workspace it started in on every backend request, so a
 * request that arrives after the person switched workspace is refused by the backend's project guard instead of
 * being filed in a portfolio of the same id there. The handler is registered against a fake ipcMain and called by
 * channel; a fake backend plays the guard (409 when the named workspace is not the active one).
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'

type Handler = (event: unknown, ...args: unknown[]) => unknown
const handlers = new Map<string, Handler>()

vi.mock('electron', () => ({
  ipcMain: { handle: (channel: string, fn: Handler) => handlers.set(channel, fn), on: () => undefined }
}))
vi.mock('../settings', () => ({
  getSettings: () => ({ orchestrationEnabled: true, webSearchEnabled: true })
}))
vi.mock('./scheduler', () => ({ batchRunning: () => false }))
vi.mock('../ai/usage', () => ({ recordUsage: () => undefined }))

type ApiRaw = (
  method: string,
  path: string,
  body?: unknown,
  headers?: Record<string, string>
) => Promise<{ status: number; body: unknown }>

/** What the mocked research does with the transport it is handed: the switch, then its write. */
const during = vi.hoisted(() => ({ step: async (_api: unknown): Promise<void> => undefined }))

vi.mock('./referenceResearch', async (importOriginal) => {
  const orig = await importOriginal<typeof import('./referenceResearch')>()
  return {
    ...orig,
    researchFamily: async (o: { api: ApiRaw; family: string }) => {
      await during.step(o.api)
      return { family: o.family, outcome: 'found' }
    }
  }
})
const plan = vi.hoisted(() => ({ families: [] as Array<{ family: string; why: string }> }))
vi.mock('./referenceRecords', () => ({
  references: {
    plan: async () => ({ families: [...plan.families], research_cap_usd: 1.5 })
  }
}))

const { registerReferenceIpc } = await import('./referenceIpc')

/** The backend: one active workspace, the guard on `X-Prism-Project`, every request recorded. */
let active: string | null = 'Main'
const seen: Array<{ method: string; path: string; project?: string; status: number }> = []
const apiRequest: ApiRaw = async (method, path, _body, headers) => {
  const named = headers?.['X-Prism-Project']
  const project = named === undefined ? undefined : decodeURIComponent(named)
  const status = project !== undefined && project !== active ? 409 : 200
  seen.push({ method, path, project, status })
  if (status === 409)
    return { status, body: { error: { code: 'project_changed', message: 'switched', situational: true } } }
  if (path === '/api/v1/system/info')
    return { status, body: { current_project: active === null ? null : { name: active } } }
  return { status, body: {} }
}

const research = (): Promise<unknown> =>
  handlers.get('orchestration:references:research')!({}, 'pf-1', null, false) as Promise<unknown>

beforeEach(() => {
  handlers.clear()
  seen.length = 0
  active = 'Main Ü'
  during.step = async () => undefined
  plan.families = [{ family: 'Shampoo', why: '' }]
  registerReferenceIpc({ apiRequest, getWindow: () => null } as never, () => undefined)
})

describe('a literature research started from Results', () => {
  it('names the workspace it started in on every request, the profile read and the research alike', async () => {
    let researched: ApiRaw | undefined
    during.step = async (api) => {
      researched = api as ApiRaw
      await researched('POST', '/api/v1/orchestration/portfolios/pf-1/references/research/r-1/finish', {})
    }
    expect(await research()).toEqual({ outcomes: [{ family: 'Shampoo', outcome: 'found' }] })
    const pinned = seen.filter((s) => s.path !== '/api/v1/system/info')
    expect(pinned.length).toBeGreaterThanOrEqual(2)
    expect(pinned.every((s) => s.project === 'Main Ü' && s.status === 200)).toBe(true)
  })

  it('is refused by the guard once the person switched workspace, never filed in the other one', async () => {
    during.step = async (api) => {
      active = 'Other'
      await (api as ApiRaw)(
        'POST',
        '/api/v1/orchestration/portfolios/pf-1/references/research/r-1/finish',
        {}
      )
    }
    await research()
    const finish = seen.find((s) => s.path.endsWith('/finish'))
    expect(finish).toMatchObject({ project: 'Main Ü', status: 409 })
  })

  it('starts no further family once its workspace is no longer the active one', async () => {
    plan.families = ['A', 'B', 'C'].map((family) => ({ family, why: '' }))
    const started: string[] = []
    during.step = async () => {
      started.push('one')
      active = 'Other'
    }
    const out = (await research()) as { outcomes: unknown[] }
    // Two lanes take the first two families together; the third waits for a lane and finds the switch.
    expect(out.outcomes).toHaveLength(2)
    expect(started).toHaveLength(2)
  })

  it('starts nothing when the active workspace cannot be read', async () => {
    active = null
    const out = (await research()) as { error?: string }
    expect(out.error).toMatch(/active workspace could not be read/)
    expect(seen.map((s) => s.path)).toEqual(['/api/v1/system/info'])
  })
})
