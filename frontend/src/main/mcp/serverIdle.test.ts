/**
 * The host ends the sessions of clients that have gone without ending them (a `claude -p` turn, a
 * crash) — and never one that is in use: a call in flight, or an event stream its client still holds.
 * Plain Node, a real listener on 127.0.0.1, raw HTTP where the test must know exactly what the client
 * holds open (the SDK client opens its event stream on its own schedule).
 */
import { request as httpRequest, type ClientRequest } from 'node:http'
import { mkdtempSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js'

import { McpHost } from './server'
import { readEndpoint } from './endpoint'
import type { ApiRaw } from '../ai/execute'
import { MCP_SESSION_IDLE_MS } from '../../shared/mcpSessionIdle'

const apiRaw: ApiRaw = async (method, path) => {
  if (path === '/api/v1/projects') return { status: 200, body: [{ name: 'proj-A', is_active: true }] }
  if (path === '/api/v1/databases') return { status: 200, body: [{ name: 'Shampoo', kind: 'foreground' }] }
  if (path === '/api/v1/setup/status') return { status: 200, body: { state: 'idle' } }
  if (method === 'POST' && path === '/api/v1/lcia/family/delete')
    return { status: 200, body: { deleted: 'Scratch' } }
  return { status: 404, body: { detail: 'not found' } }
}

/** The approval card, held open until the test answers it. */
let approve: ((v: unknown) => void) | null = null

let userData: string
let host: McpHost
let url: string

beforeAll(async () => {
  userData = mkdtempSync(join(tmpdir(), 'prism-mcp-idle-'))
  host = new McpHost({
    version: '0.0.0-test',
    userData: () => userData,
    apiRaw,
    emit: () => undefined,
    currentModel: async () => 'Shampoo',
    session: {
      ui: (_sid, _client, _db, name) =>
        name === 'approve_tool'
          ? new Promise((resolve) => {
              approve = resolve
            })
          : Promise.reject(new Error('No window available for the UI action.')),
      settings: () => ({ disabledTools: [], preferredBackground: '', eurostatEnabled: false })
    }
  })
  url = await host.start()
})

afterAll(async () => {
  await host.stop()
  rmSync(userData, { recursive: true, force: true })
})

const token = (): string => readEndpoint(userData)!.token
const later = (): number => Date.now() + MCP_SESSION_IDLE_MS + 1000

interface Answer {
  status: number
  sessionId?: string
  body: string
}

/** One request; resolves with the whole answer. `hold` keeps a GET stream open instead. */
function send(
  method: string,
  opts: { sid?: string; body?: unknown; hold?: (req: ClientRequest, status: number) => void } = {}
): Promise<Answer> {
  const u = new URL(url)
  return new Promise((resolve, reject) => {
    const req = httpRequest(
      {
        host: u.hostname,
        port: u.port,
        path: u.pathname,
        method,
        headers: {
          authorization: `Bearer ${token()}`,
          accept: method === 'GET' ? 'text/event-stream' : 'application/json, text/event-stream',
          'content-type': 'application/json',
          ...(opts.sid ? { 'mcp-session-id': opts.sid } : {})
        }
      },
      (res) => {
        if (opts.hold) {
          opts.hold(req, res.statusCode ?? 0)
          res.on('error', () => undefined)
          res.resume()
          return
        }
        let body = ''
        res.setEncoding('utf8')
        res.on('data', (c: string) => (body += c))
        res.on('end', () =>
          resolve({
            status: res.statusCode ?? 0,
            sessionId: res.headers['mcp-session-id'] as string | undefined,
            body
          })
        )
      }
    )
    req.on('error', (e) => (opts.hold ? undefined : reject(e)))
    req.end(opts.body === undefined ? undefined : JSON.stringify(opts.body))
  })
}

/** A session opened by hand: initialize + initialized, and no event stream. */
async function open(): Promise<string> {
  const init = await send('POST', {
    body: {
      jsonrpc: '2.0',
      id: 1,
      method: 'initialize',
      params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'raw', version: '1' } }
    }
  })
  expect(init.status).toBe(200)
  const sid = init.sessionId!
  expect(
    (await send('POST', { sid, body: { jsonrpc: '2.0', method: 'notifications/initialized' } })).status
  ).toBe(202)
  return sid
}

const alive = (sid: string): boolean => host.sessions().some((s) => s.id === sid)

async function until(cond: () => Promise<boolean> | boolean, ms = 3000): Promise<boolean> {
  for (const end = Date.now() + ms; Date.now() < end; await new Promise((r) => setTimeout(r, 20)))
    if (await cond()) return true
  return false
}

describe('McpHost: sessions whose client has gone', () => {
  it('ends a silent session after the idle span, and tells a late request why', async () => {
    const sid = await open()
    // Not yet: a minute short of the span.
    expect(await host.endIdleSessions(Date.now() + MCP_SESSION_IDLE_MS - 60_000)).not.toContain(sid)
    expect(alive(sid)).toBe(true)
    expect(await host.endIdleSessions(later())).toContain(sid)
    expect(alive(sid)).toBe(false)
    // The protocol's answer to a session that is gone is 404 — with the reason, for the bridge apart.
    const late = await send('POST', {
      sid,
      body: { jsonrpc: '2.0', id: 2, method: 'tools/call', params: { name: 'list_models', arguments: {} } }
    })
    expect(late.status).toBe(404)
    const body = JSON.parse(late.body) as { error: string; reason: string }
    expect(body.reason).toBe('PrismLCA ended this session after an hour without a call from its client.')
    expect(body.error).toMatch(/initialize request/)
    // A session the host never had is still just unknown.
    const never = JSON.parse((await send('POST', { sid: 'nope', body: {} })).body) as Record<string, unknown>
    expect(never).toEqual({ error: 'Unknown session — initialize again.' })
  })

  it('never ends a session while a call of it waits, and counts the silence from the call’s end', async () => {
    const sid = await open()
    approve = null
    const call = send('POST', {
      sid,
      body: {
        jsonrpc: '2.0',
        id: 3,
        method: 'tools/call',
        params: { name: 'manage_method_family', arguments: { action: 'delete', family: 'Scratch' } }
      }
    })
    expect(await until(() => approve !== null)).toBe(true)
    // The approval card has waited longer than the span: the session is in use all the same.
    expect(await host.endIdleSessions(later())).not.toContain(sid)
    expect(alive(sid)).toBe(true)
    const done = Date.now()
    approve!({ approved: true })
    expect((await call).status).toBe(200)
    // Silence starts when the call ended, not when it began.
    expect(host.sessions().find((s) => s.id === sid)!.lastSeen).toBeGreaterThanOrEqual(done)
    expect(await host.endIdleSessions(done + MCP_SESSION_IDLE_MS - 1000)).not.toContain(sid)
    expect(await host.endIdleSessions(later() + 5000)).toContain(sid)
  })

  it('never ends a session the user set to ask before every change: its successor would ask less', async () => {
    const sid = await open()
    expect(host.setApproval(sid, 'every-write')).toBe(true)
    expect(await host.endIdleSessions(later())).not.toContain(sid)
    expect(alive(sid)).toBe(true)
    // The default mode loosens nothing a new session would not have: it goes like any other.
    expect(host.setApproval(sid, 'irreversible')).toBe(true)
    expect(await host.endIdleSessions(later())).toContain(sid)
  })

  it('keeps a session whose client holds its event stream, and ends it once the stream closes', async () => {
    const sid = await open()
    let stream: ClientRequest | null = null
    let status = 0
    void send('GET', {
      sid,
      hold: (req, s) => {
        stream = req
        status = s
      }
    })
    expect(await until(() => stream !== null)).toBe(true)
    expect(status).toBe(200)
    // Connected — however long it has been quiet.
    expect(await host.endIdleSessions(later())).not.toContain(sid)
    expect(alive(sid)).toBe(true)
    // The client exits: its connection closes, and the session is idle from then on.
    stream!.destroy()
    expect(await until(async () => (await host.endIdleSessions(later() + 5000)).includes(sid))).toBe(true)
  })

  it('ends the session of an SDK client that went without its DELETE', async () => {
    const t = new StreamableHTTPClientTransport(new URL(url), {
      requestInit: { headers: { Authorization: `Bearer ${token()}` } }
    })
    const c = new Client({ name: 'claude-code', version: '2.1' })
    const before = new Set(host.sessions().map((s) => s.id))
    await c.connect(t)
    const sid = host.sessions().find((s) => !before.has(s.id))!.id
    // What a `claude -p` turn does at its end: the process goes, nothing is sent.
    await t.close()
    expect(await until(async () => (await host.endIdleSessions(later() + 5000)).includes(sid))).toBe(true)
    expect(alive(sid)).toBe(false)
  })
})
