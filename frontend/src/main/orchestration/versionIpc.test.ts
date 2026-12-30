import { beforeEach, describe, expect, it, vi } from 'vitest'

/** A model of a version becomes a model of its own: read from the mode, written by the core, in one workspace. */
type Handler = (event: unknown, ...args: unknown[]) => Promise<unknown>
const handlers = new Map<string, Handler>()
const settings = { orchestrationEnabled: true }

vi.mock('electron', () => ({
  ipcMain: { handle: (channel: string, fn: Handler) => handlers.set(channel, fn), on: () => undefined }
}))
vi.mock('../settings', () => ({ getSettings: () => settings }))

const { registerVersionIpc } = await import('./versionIpc')

let refusal: { status: number; body: unknown } | null = null
const seen: Array<{ method: string; path: string; body?: unknown; project?: string }> = []
const apiRequest = async (
  method: string,
  path: string,
  body?: unknown,
  headers?: Record<string, string>
): Promise<{ status: number; body: unknown }> => {
  if (path === '/api/v1/system/info') return { status: 200, body: { current_project: { name: 'Main' } } }
  seen.push({ method, path, body, project: headers?.['X-Prism-Project'] })
  if (method === 'GET') return { status: 200, body: { model: 'm', archive: 'cGFja2Vk' } }
  return refusal ?? { status: 200, body: { database: 'm (v1)', source: 'm', created: true } }
}
const open = (): Promise<unknown> =>
  handlers.get('orchestration:version:open-copy')!(
    {},
    { versionId: 'v/1', productId: 'p', name: 'm (v1)', birth: 'b-1' }
  )

beforeEach(() => {
  seen.length = 0
  refusal = null
  settings.orchestrationEnabled = true
  registerVersionIpc({ apiRequest, getWindow: () => null } as never)
})

describe('opening a model of a version as a copy', () => {
  it('hands the stored model to the core under the birth id, both in the workspace of the click', async () => {
    expect(await open()).toEqual({ database: 'm (v1)' })
    expect(seen).toEqual([
      {
        method: 'GET',
        path: '/api/v1/orchestration/versions/v%2F1/products/p/model',
        body: undefined,
        project: 'Main'
      },
      {
        method: 'POST',
        path: '/api/v1/databases/foreground/from-archive',
        body: { archive: 'cGFja2Vk', name: 'm (v1)', birth: 'b-1' },
        project: 'Main'
      }
    ])
  })

  it('says the refusal in the backend’s words', async () => {
    refusal = { status: 409, body: { error: { message: 'A model named ‘m’ already exists.', code: 'x' } } }
    expect(await open()).toEqual({ error: 'A model named ‘m’ already exists.' })
  })

  it('writes nothing with the mode switched off', async () => {
    settings.orchestrationEnabled = false
    expect(await open()).toHaveProperty('error')
    expect(seen).toEqual([])
  })
})
