/**
 * A chat that something other than the panel drives (runHost.ts): the window can neither send into it nor
 * queue steering for it, and its Stop goes to the driver. Handlers registered against a fake ipcMain.
 */
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { mkdtempSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'

const dir = mkdtempSync(join(tmpdir(), 'prism-driven-ipc-'))

type Handler = (event: unknown, ...args: unknown[]) => unknown
const handlers = new Map<string, Handler>()

vi.mock('electron', () => ({
  app: { getPath: () => dir, getAppPath: () => dir, isPackaged: false },
  ipcMain: { handle: (channel: string, fn: Handler) => handlers.set(channel, fn), on: () => undefined },
  BrowserWindow: { getAllWindows: () => [] }
}))

let agentRuns = 0
vi.mock('../ai/agent', () => ({
  newTurnId: () => 'turn-1',
  runAgent: async () => {
    agentRuns++
    return { text: 'done', aborted: false, outcome: 'answered', turnId: 'turn-1', trace: [] }
  }
}))
vi.mock('../ai/client', () => ({ transcribeAudio: async () => '' }))

const { registerChatIpc } = await import('./chat')
const { RunHost } = await import('../ai/runHost')
const { UiBridge } = await import('./uiBridge')

const apiRequest = async (_m: string, path: string): Promise<{ status: number; body: unknown }> =>
  path === '/api/v1/system/info'
    ? { status: 200, body: { current_project: { name: 'Main' } } }
    : { status: 200, body: {} }

let host: InstanceType<typeof RunHost>
let stopped = 0
beforeEach(() => {
  handlers.clear()
  agentRuns = 0
  stopped = 0
  host = new RunHost(new Map())
  registerChatIpc(
    { apiRequest, getWindow: () => null },
    host,
    new UiBridge({ getWindow: () => null, emit: () => {} })
  )
  host.setDriver('c1', {
    kind: 'batch',
    id: 'r1',
    label: 'the batch run “Autumn”',
    takeOver: async () => host.setDriver('c1', null),
    stop: async () => void stopped++
  })
})

const send = (chatId: string): unknown =>
  handlers.get('ai:send')!(null, { chatId, model: '', activeDb: 'Twin', history: [], userText: 'hi' })

describe('a chat driven by something other than the panel', () => {
  it('takes no message and no steering from the window, and says who drives it', async () => {
    await expect(Promise.resolve().then(() => send('c1'))).rejects.toThrow(
      'This chat is driven by the batch run “Autumn”. Take over to write in it.'
    )
    expect(await handlers.get('ai:steer')!(null, 'c1', 'also this')).toEqual({ queued: false })
    expect(await handlers.get('ai:driverOf')!(null, 'c1')).toEqual({
      kind: 'batch',
      id: 'r1',
      label: 'the batch run “Autumn”'
    })
    expect(agentRuns).toBe(0)
    // Another chat is untouched.
    expect(await send('c2')).toEqual({ ok: true, persisted: true })
  })

  it('hands Stop to the driver, and is the panel’s again after Take over', async () => {
    await handlers.get('ai:cancel')!(null, 'c1')
    expect(stopped).toBe(1)
    expect(await handlers.get('ai:takeOver')!(null, 'c1')).toEqual({ ok: true })
    expect(await handlers.get('ai:driverOf')!(null, 'c1')).toBeNull()
    expect(await send('c1')).toEqual({ ok: true, persisted: true })
    expect(agentRuns).toBe(1)
  })
})
