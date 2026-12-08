/**
 * The MCP host under plain Node: a real HTTP listener on 127.0.0.1, the SDK's own client against
 * it, a fake backend behind it. No Electron, no window — UI tools answer with the bridge's error.
 */
import { request as httpRequest } from 'node:http'
import { connect, type Socket } from 'node:net'
import { mkdtempSync, existsSync, rmSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { Client } from '@modelcontextprotocol/sdk/client/index.js'
import { StreamableHTTPClientTransport } from '@modelcontextprotocol/sdk/client/streamableHttp.js'

import { setProgressEvery, McpHost } from './server'
import { endpointPath, endpointProof, readEndpoint } from './endpoint'
import type { ApiRaw } from '../ai/execute'
import { modelStandingReader } from '../orchestration/modelStanding'
import type { McpEvent } from '../../shared/ipc'

const apiCalls: Array<{ method: string; path: string; headers?: Record<string, string> }> = []
/** The app's state as the fake backend reports it: an import in flight blocks writes. */
let importing = false
/** The project the fake backend has open; a request naming another is refused like the real one. */
let currentProject = 'proj-A'
/** The fake backend cannot name a project at all (503 on the list). */
let projectsDown = false
/** Settings as the user may change them while a session is open. */
let disabled: string[] = []
let eurostatOn = true
/** The orchestration mode's switch; with it on, 'Shampoo' is accepted in a portfolio, 'Conditioner' waits for
 *  review there and 'Soap' is outdated. */
let orchestrationOn = false
/** The window, as the test wants it: absent by default (the bridge's own error), or answering. */
let uiImpl: (name: string, args: Record<string, unknown>) => Promise<unknown> = async () => {
  throw new Error('No window available for the UI action.')
}
const apiRaw: ApiRaw = async (method, path, _body, headers) => {
  apiCalls.push({ method, path, headers })
  const named = headers?.['X-Prism-Project'] ? decodeURIComponent(headers['X-Prism-Project']) : undefined
  if (named && named !== currentProject)
    return {
      status: 409,
      body: {
        error: {
          code: 'project_changed',
          situational: true,
          message: `The active workspace changed: this session was opened on "${named}", the app now has "${currentProject}". Reconnect to continue in the current workspace.`
        }
      }
    }
  if (path === '/api/v1/projects')
    return projectsDown
      ? { status: 503, body: 'down' }
      : { status: 200, body: [{ name: currentProject, is_active: true }] }
  if (path === '/api/v1/databases')
    return {
      status: 200,
      body: [
        { name: 'Shampoo', kind: 'foreground' },
        { name: 'Conditioner', kind: 'foreground' },
        { name: 'Soap', kind: 'foreground' },
        { name: 'SOAP', kind: 'foreground' },
        { name: 'ecoinvent-3.12-cutoff', kind: 'background' },
        { name: 'My processes', kind: 'library' }
      ]
    }
  if (path.startsWith('/api/v1/study?')) return { status: 200, body: { goal: 'Footprint of 1 l shampoo' } }
  if (path.startsWith('/api/v1/orchestration/model?')) {
    // Like the backend: a name exactly as given, an input's uid as the model holding it.
    const q = new URLSearchParams(path.split('?')[1])
    const db =
      q.get('database') ?? ({ 'cond-1': 'Conditioner' } as Record<string, string>)[q.get('uid') ?? ''] ?? null
    const portfolio = { id: 'pf', name: 'Drugstore' }
    const product = { id: 'p1', name: db }
    const at = (model: unknown): { status: number; body: unknown } => ({
      status: 200,
      body: { database: db, model }
    })
    if (db === 'Shampoo' || db === 'SOAP')
      return at({ state: 'accepted', stale_reason: null, portfolio, product })
    if (db === 'Conditioner') return at({ state: 'needs_review', stale_reason: null, portfolio, product })
    if (db === 'Soap')
      return at({ state: 'stale', stale_reason: 'Changed outside a run: Deleted x.', portfolio, product })
    return at(null)
  }
  if (path.startsWith('/api/v1/ai/skills')) return { status: 200, body: { skills: [] } }
  if (path === '/api/v1/setup/status') return { status: 200, body: { state: importing ? 'running' : 'idle' } }
  if (method === 'POST' && path.startsWith('/api/v1/model/')) return { status: 200, body: { ok: true } }
  // The irreversible example of the approval tests (a method family is gone for good).
  if (method === 'POST' && path === '/api/v1/lcia/family/delete')
    return { status: 200, body: { deleted: 'Scratch' } }
  return { status: 404, body: { detail: 'not found' } }
}

let userData: string
let host: McpHost
let url: string
const events: McpEvent[] = []

beforeAll(async () => {
  userData = mkdtempSync(join(tmpdir(), 'prism-mcp-'))
  host = new McpHost({
    version: '0.0.0-test',
    userData: () => userData,
    apiRaw,
    emit: (ev) => events.push(ev),
    currentModel: async () => 'Shampoo',
    session: {
      ui: (_sid, _client, _db, name, args) => uiImpl(name, args),
      settings: () => ({ disabledTools: disabled, preferredBackground: '', eurostatEnabled: eurostatOn }),
      eurostat: async () => ({ rows: [] }),
      modelStanding: modelStandingReader(() => orchestrationOn)
    }
  })
  url = await host.start()
})

afterAll(async () => {
  await host.stop()
  rmSync(userData, { recursive: true, force: true })
})

function client(): { c: Client; t: StreamableHTTPClientTransport } {
  const token = readEndpoint(userData)!.token
  const t = new StreamableHTTPClientTransport(new URL(url), {
    requestInit: { headers: { Authorization: `Bearer ${token}` } }
  })
  const c = new Client({ name: 'test-client', version: '9.9' })
  return { c, t }
}

/** A raw request with full control over the headers (fetch forbids setting Host). */
function raw(opts: { headers: Record<string, string>; body?: string; method?: string }): Promise<number> {
  const u = new URL(url)
  return new Promise((resolve, reject) => {
    const req = httpRequest(
      {
        host: u.hostname,
        port: u.port,
        path: u.pathname,
        method: opts.method ?? 'POST',
        headers: opts.headers
      },
      (res) => {
        res.resume()
        res.on('end', () => resolve(res.statusCode ?? 0))
      }
    )
    req.on('error', reject)
    req.end(opts.body)
  })
}

describe('McpHost', () => {
  it('publishes its endpoint while running', () => {
    const info = readEndpoint(userData)!
    expect(info.url).toBe(url)
    expect(info.token.length).toBeGreaterThan(30)
    expect(info.pid).toBe(process.pid)
    expect(events.some((e) => e.type === 'status' && e.running)).toBe(true)
  })

  it('refuses without the token, and refuses a foreign Host header', async () => {
    const init = JSON.stringify({
      jsonrpc: '2.0',
      id: 1,
      method: 'initialize',
      params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'x', version: '1' } }
    })
    const headers = { 'content-type': 'application/json', accept: 'application/json, text/event-stream' }
    expect(await raw({ headers, body: init })).toBe(401)
    const token = readEndpoint(userData)!.token
    expect(await raw({ headers: { ...headers, authorization: 'Bearer wrong' }, body: init })).toBe(401)
    expect(
      await raw({
        headers: { ...headers, authorization: `Bearer ${token}`, host: 'evil.example' },
        body: init
      })
    ).toBe(403)
    // The health probe is authenticated too.
    expect(await raw({ method: 'GET', headers: {} })).toBe(401)
  })

  it('serves the catalogue, pins the session to the open model, and answers orientation', async () => {
    const { c, t } = client()
    await c.connect(t)
    expect(c.getInstructions()).toMatch(/FIRST call `orientation`/)
    const { tools } = await c.listTools()
    expect(tools[0].name).toBe('orientation')
    expect(tools.map((x) => x.name)).toContain('get_current_model')
    expect(tools.map((x) => x.name)).not.toContain('research_web')

    const current = await c.callTool({ name: 'get_current_model', arguments: {} })
    const text = (current.content as Array<{ type: string; text: string }>)[0].text
    expect(JSON.parse(text).active_model).toBe('Shampoo')

    const orient = await c.callTool({ name: 'orientation', arguments: {} })
    const o = (orient.content as Array<{ type: string; text: string }>)[0].text
    expect(o).toContain('`Shampoo`')
    expect(o).toContain('Footprint of 1 l shampoo')
    expect(o).toContain('`ecoinvent-3.12-cutoff`')
    expect(o).toContain('(test-client)')

    // The session is visible to the app, named after the client.
    const s = host.sessions()
    expect(s).toHaveLength(1)
    expect(s[0].clientName).toBe('test-client')
    expect(s[0].activeDb).toBe('Shampoo')
    expect(s[0].recent.map((r) => r.tool)).toEqual(['get_current_model', 'orientation'])
    await t.terminateSession()
    await c.close()
  })

  it('tells where the model stands in a portfolio: in the orientation, the current model and on opening another', async () => {
    const { c, t } = client()
    await c.connect(t)
    const text = (r: Awaited<ReturnType<Client['callTool']>>): string =>
      (r.content as Array<{ text: string }>)[0].text
    const asked = (): number => apiCalls.filter((a) => a.path.startsWith('/api/v1/orchestration/')).length
    // Switched off: not a single request, and nothing said.
    const before = asked()
    expect(text(await c.callTool({ name: 'orientation', arguments: {} }))).not.toContain('- Standing:')
    expect(
      JSON.parse(text(await c.callTool({ name: 'get_current_model', arguments: {} })))
    ).not.toHaveProperty('standing')
    expect(asked()).toBe(before)

    orchestrationOn = true
    const o = text(await c.callTool({ name: 'orientation', arguments: {} }))
    expect(o).toContain(
      '- Model: `Shampoo`\n- Standing: A batch run of the orchestration mode built this model for the product ' +
        '“Shampoo”, and it is accepted in portfolio “Drugstore”. Any change to it marks it outdated'
    )
    expect(
      JSON.parse(text(await c.callTool({ name: 'get_current_model', arguments: {} }))).standing
    ).toContain('ask the user before a change they did not ask for')
    uiImpl = async (name, args) =>
      name === 'open_model' ? { ok: true, opened: args.database } : { ok: true }
    const opened = JSON.parse(
      text(await c.callTool({ name: 'canvas_view', arguments: { action: 'open_model', database: 'Soap' } }))
    )
    expect(opened.standing).toContain(
      'it is outdated in portfolio “Drugstore” (Changed outside a run: Deleted x)'
    )
    // The reads went out under the session's workspace, like every other request of the session.
    expect(apiCalls.filter((a) => a.path.startsWith('/api/v1/orchestration/')).at(-1)?.headers).toMatchObject(
      {
        'X-Prism-Project': encodeURIComponent('proj-A')
      }
    )
    orchestrationOn = false
    uiImpl = async () => {
      throw new Error('No window available for the UI action.')
    }
    await t.terminateSession()
    await c.close()
  })

  it('holds the first change to an accepted model it was not told about, once', async () => {
    const { c, t } = client()
    await c.connect(t)
    const text = (r: Awaited<ReturnType<Client['callTool']>>): string =>
      (r.content as Array<{ text: string }>)[0].text
    const created = (): number =>
      apiCalls.filter((a) => a.path === '/api/v1/model/activities' && a.method === 'POST').length
    const asked = (): number => apiCalls.filter((a) => a.path.startsWith('/api/v1/orchestration/')).length
    // Switched off: a write runs at once and nothing is asked.
    let before = asked()
    let made = created()
    await c.callTool({ name: 'create_process', arguments: { name: 'Bottle' } })
    expect(created()).toBe(made + 1)
    expect(asked()).toBe(before)

    orchestrationOn = true
    // No orientation in this session: its first write to its own model, accepted, is held with the standing…
    made = created()
    const held = await c.callTool({ name: 'create_process', arguments: { name: 'Cap' } })
    expect(held.isError).toBe(true)
    expect(text(held)).toContain("This call did not run: it is this session's first change to `Shampoo`")
    expect(text(held)).toContain(
      'it is accepted in portfolio “Drugstore”. Any change to it marks it outdated'
    )
    expect(text(held)).toContain('If the user asked for this change, send the same call again and it runs.')
    expect(created()).toBe(made)
    // …and the same call sent again runs, without asking a second time.
    before = asked()
    expect((await c.callTool({ name: 'create_process', arguments: { name: 'Cap' } })).isError).toBeFalsy()
    expect(created()).toBe(made + 1)
    expect(asked()).toBe(before)
    // A model named by `database` that is not at stake (outdated, or in no portfolio) passes at once.
    for (const database of ['Soap', 'Lotion']) {
      made = created()
      expect(
        (await c.callTool({ name: 'create_process', arguments: { database, name: 'Label' } })).isError
      ).toBeFalsy()
      expect(created()).toBe(made + 1)
    }
    // A model linked only as an input's supplier is not changed, so nothing is asked about it…
    const askedFor = (db: string): number =>
      apiCalls.filter((a) => a.path === `/api/v1/orchestration/model?database=${db}`).length
    const link = {
      action: 'add',
      activity_database: 'Lotion',
      activity_code: 'p1',
      input_database: 'Conditioner',
      input_code: 'c1',
      amount: 1
    }
    expect((await c.callTool({ name: 'edit_exchange', arguments: link })).isError).toBeFalsy()
    expect(askedFor('Conditioner')).toBe(0)
    // …but one whose processes a call tags is, even when it names it only inside its keys.
    const tag = {
      action: 'assign',
      group: 'Phase',
      value: 'Use',
      keys: [{ database: 'Conditioner', code: 'c1' }]
    }
    const tagged = await c.callTool({ name: 'edit_tags', arguments: tag })
    expect(tagged.isError).toBe(true)
    expect(text(tagged)).toContain("it is this session's first change to `Conditioner`")
    expect(text(tagged)).toContain('it waits for review in portfolio “Drugstore”')
    orchestrationOn = false
    await t.terminateSession()
    await c.close()
  })

  it('holds a change that reaches an accepted model by another spelling or by an input, never one that lands in no model', async () => {
    const { c, t } = client()
    await c.connect(t)
    orchestrationOn = true
    const text = (r: Awaited<ReturnType<Client['callTool']>>): string =>
      (r.content as Array<{ text: string }>)[0].text
    const asked = (): number => apiCalls.filter((a) => a.path.startsWith('/api/v1/orchestration/')).length
    // A new model and a method change no model: nothing is asked, nothing held — not even the session's own
    // accepted model, which it has not heard about.
    let before = asked()
    for (const args of [
      { name: 'manage_model', arguments: { action: 'create', name: 'Lotion' } },
      { name: 'edit_lcia_method', arguments: { action: 'create', name: 'My method' } }
    ])
      expect(text(await c.callTool(args))).not.toContain('This call did not run')
    expect(asked()).toBe(before)
    // An input named by its uid alone is tagged in whichever model holds it: that model's standing comes first.
    const tagged = await c.callTool({
      name: 'edit_tags',
      arguments: { action: 'assign', group: 'Phase', value: 'Use', keys: [{ uid: 'cond-1' }] }
    })
    expect(text(tagged)).toContain(
      "This call did not run: it is this session's first change to `Conditioner`"
    )
    expect(text(tagged)).toContain('it waits for review in portfolio “Drugstore”')
    expect(apiCalls.at(-1)?.path).toBe('/api/v1/orchestration/model?uid=cond-1')
    // Another spelling reaches the accepted model, and is held under the model's own name…
    const spelled = await c.callTool({
      name: 'create_process',
      arguments: { database: 'shampoo', name: 'Cap' }
    })
    expect(text(spelled)).toContain("it is this session's first change to `Shampoo`")
    // …and once it was said, no spelling that reaches it asks again.
    before = asked()
    for (const database of ['shampoo', 'Shampoo', 'SHAMPOO'])
      expect(
        text(await c.callTool({ name: 'create_process', arguments: { database, name: `Cap ${database}` } }))
      ).not.toContain('This call did not run')
    expect(asked()).toBe(before)
    // Two models whose names differ only in case are two models: hearing about one says nothing of the other.
    expect(
      text(await c.callTool({ name: 'create_process', arguments: { database: 'Soap', name: 'Bar' } }))
    ).not.toContain('This call did not run')
    expect(
      text(await c.callTool({ name: 'create_process', arguments: { database: 'SOAP', name: 'Bar' } }))
    ).toContain("This call did not run: it is this session's first change to `SOAP`")
    orchestrationOn = false
    await t.terminateSession()
    await c.close()
  })

  it('stamps every backend call with a per-call turn and the client label', async () => {
    const { c, t } = client()
    await c.connect(t)
    // undo is irreversible: without a window to show the card, the default mode refuses it.
    expect(host.setApproval(host.sessions()[0].id, 'never')).toBe(true)
    apiCalls.length = 0
    await c.callTool({ name: 'history', arguments: { action: 'undo' } })
    const call = apiCalls.find((x) => x.method === 'POST' && x.path.startsWith('/api/v1/model/'))!
    expect(call.headers?.['X-Prism-Client']).toBe('test-client 9.9')
    expect(call.headers?.['X-Prism-Turn']).toMatch(/^mcp-[0-9a-f]{8}-\d+$/)
    // A mutation asks the app to reload the model on screen.
    expect(events.some((e) => e.type === 'refresh' && e.database === 'Shampoo')).toBe(true)
    await t.terminateSession()
    await c.close()
  })

  it('answers a UI tool without a window with a readable error, not a hang', async () => {
    const { c, t } = client()
    await c.connect(t)
    const r = await c.callTool({ name: 'get_canvas', arguments: {} })
    expect(r.isError).toBe(true)
    expect((r.content as Array<{ text: string }>)[0].text).toMatch(/No window/)
    await t.terminateSession()
    await c.close()
  })

  it('asks the user before an irreversible call and refuses when unanswered or declined', async () => {
    const { c, t } = client()
    await c.connect(t)
    const text = (r: Awaited<ReturnType<Client['callTool']>>): string =>
      (r.content as Array<{ text: string }>)[0].text
    // Deleting a method family is irreversible (undo is not since V390: the agent may take back its
    // own change without a card). Default mode, no window: the card cannot be shown, the call is refused
    // with the way out.
    let r = await c.callTool({
      name: 'manage_method_family',
      arguments: { action: 'delete', family: 'Scratch' }
    })
    expect(r.isError).toBe(true)
    expect(text(r)).toMatch(/approval in the PrismLCA window/)
    expect(text(r)).toMatch(/canvas_view/)
    // The user declines on the card.
    const seen: Array<{ name: string; args: Record<string, unknown> }> = []
    uiImpl = async (name, args) => {
      seen.push({ name, args })
      return { approved: false }
    }
    r = await c.callTool({ name: 'manage_method_family', arguments: { action: 'delete', family: 'Scratch' } })
    expect(r.isError).toBe(true)
    expect(text(r)).toMatch(/Declined by the user/)
    expect(seen[0]).toMatchObject({
      name: 'approve_tool',
      args: { tool: 'manage_method_family', effect: 'irreversible' }
    })
    // The user approves: the call runs, stamped like any other.
    uiImpl = async () => ({ approved: true })
    apiCalls.length = 0
    r = await c.callTool({ name: 'manage_method_family', arguments: { action: 'delete', family: 'Scratch' } })
    expect(r.isError).toBe(false)
    expect(apiCalls.some((x) => x.method === 'POST' && x.path === '/api/v1/lcia/family/delete')).toBe(true)
    // A plain write never shows a card in the default mode; a read never does in any mode.
    uiImpl = async (name) => ({ ok: true, asked: name })
    host.setApproval(host.sessions()[0].id, 'every-write')
    seen.length = 0
    uiImpl = async (name, args) => {
      seen.push({ name, args })
      return name === 'approve_tool' ? { approved: true } : { ok: true }
    }
    await c.callTool({ name: 'canvas_view', arguments: { action: 'layout' } })
    expect(seen.map((s) => s.name)).toEqual(['approve_tool', 'auto_layout'])
    seen.length = 0
    await c.callTool({ name: 'get_current_model', arguments: {} })
    expect(seen.map((s) => s.name)).toEqual(['get_state'])
    uiImpl = async () => {
      throw new Error('No window available for the UI action.')
    }
    await t.terminateSession()
    await c.close()
  })

  it('tells the client every interval that a card is waiting on the user (V3: progress)', async () => {
    setProgressEvery(15)
    const { c, t } = client()
    await c.connect(t)
    uiImpl = (name) =>
      name === 'approve_tool'
        ? new Promise((resolve) => setTimeout(() => resolve({ approved: false }), 120))
        : Promise.resolve({ ok: true })
    const messages: string[] = []
    const r = await c.callTool(
      { name: 'manage_method_family', arguments: { action: 'delete', family: 'Scratch' } },
      undefined,
      { onprogress: (p) => messages.push(p.message ?? '') }
    )
    expect(r.isError).toBe(true)
    expect(messages.length).toBeGreaterThan(0)
    expect(messages[0]).toMatch(/Waiting for the user's approval in PrismLCA \(1 min of up to 15\)/)
    setProgressEvery(30_000)
    uiImpl = async () => {
      throw new Error('No window available for the UI action.')
    }
    await t.terminateSession()
    await c.close()
  })

  it('reports the window state with the model, and follows open_model deliberately', async () => {
    uiImpl = async (name, args) =>
      name === 'get_state' ? { view: 'model', selected: ['p1'] } : { ok: true, opened: args.database }
    const { c, t } = client()
    await c.connect(t)
    const text = (r: Awaited<ReturnType<Client['callTool']>>): string =>
      (r.content as Array<{ text: string }>)[0].text
    let r = await c.callTool({ name: 'get_current_model', arguments: {} })
    expect(JSON.parse(text(r))).toMatchObject({
      active_model: 'Shampoo',
      app: { view: 'model', selected: ['p1'] }
    })
    r = await c.callTool({ name: 'canvas_view', arguments: { action: 'open_model', database: 'Soap' } })
    expect(r.isError).toBe(false)
    r = await c.callTool({ name: 'get_current_model', arguments: {} })
    expect(JSON.parse(text(r)).active_model).toBe('Soap')
    expect(host.sessions()[0].activeDb).toBe('Soap')
    uiImpl = async () => {
      throw new Error('No window available for the UI action.')
    }
    await t.terminateSession()
    await c.close()
  })

  it('holds writes while a background import runs, and lets reads through', async () => {
    const { c, t } = client()
    await c.connect(t)
    const text = (r: Awaited<ReturnType<Client['callTool']>>): string =>
      (r.content as Array<{ text: string }>)[0].text
    importing = true
    let r = await c.callTool({ name: 'edit_tags', arguments: { action: 'create_group', group: 'phase' } })
    expect(r.isError).toBe(true)
    expect(text(r)).toMatch(/importing a background database/)
    r = await c.callTool({ name: 'get_current_model', arguments: {} })
    expect(r.isError).toBe(false)
    importing = false
    await t.terminateSession()
    await c.close()
  })

  it('refuses a tool the user switched off after the session started', async () => {
    const { c, t } = client()
    await c.connect(t)
    const text = (r: Awaited<ReturnType<Client['callTool']>>): string =>
      (r.content as Array<{ text: string }>)[0].text
    expect((await c.listTools()).tools.map((x) => x.name)).toContain('eurostat_eol')
    disabled = ['edit_tags']
    eurostatOn = false
    let r = await c.callTool({ name: 'edit_tags', arguments: { action: 'create_group', group: 'phase' } })
    expect(r.isError).toBe(true)
    expect(text(r)).toMatch(/switched off/)
    r = await c.callTool({ name: 'eurostat_eol', arguments: { dataset: 'env_wasoper', queries: [] } })
    expect(r.isError).toBe(true)
    expect(text(r)).toMatch(/switched off/)
    // The catalogue as advertised does not move under the client.
    expect((await c.listTools()).tools.map((x) => x.name)).toContain('edit_tags')
    disabled = []
    eurostatOn = true
    await t.terminateSession()
    await c.close()
  })

  it('binds the session to the project it was opened on, and ends it when the app switches', async () => {
    const { c, t } = client()
    await c.connect(t)
    const text = (r: Awaited<ReturnType<Client['callTool']>>): string =>
      (r.content as Array<{ text: string }>)[0].text
    expect(host.sessions()[0].project).toBe('proj-A')
    apiCalls.length = 0
    let r = await c.callTool({ name: 'list_models', arguments: {} })
    expect(r.isError).toBe(false)
    expect(apiCalls.find((x) => x.path === '/api/v1/databases')?.headers?.['X-Prism-Project']).toBe('proj-A')
    currentProject = 'proj-B'
    r = await c.callTool({ name: 'list_models', arguments: {} })
    expect(r.isError).toBe(true)
    expect(text(r)).toMatch(/active workspace changed/)
    r = await c.callTool({ name: 'get_current_model', arguments: {} })
    expect(r.isError).toBe(true)
    expect(text(r)).toMatch(/session has ended/)
    currentProject = 'proj-A'
    await t.terminateSession().catch(() => undefined)
    await c.close().catch(() => undefined)
  })

  it('refuses to open a session while the backend names no project, and encodes Unicode names', async () => {
    projectsDown = true
    const { c, t } = client()
    await expect(c.connect(t)).rejects.toThrow()
    projectsDown = false
    expect(host.sessions()).toEqual([])
    currentProject = 'Müller 研究'
    const { c: c2, t: t2 } = client()
    await c2.connect(t2)
    apiCalls.length = 0
    const r = await c2.callTool({ name: 'list_models', arguments: {} })
    expect(r.isError).toBe(false)
    const sent = apiCalls.find((x) => x.path === '/api/v1/databases')?.headers?.['X-Prism-Project']
    expect(sent).toBe(encodeURIComponent('Müller 研究'))
    expect(/^[\x21-\x7e]+$/.test(sent!)).toBe(true) // printable ASCII on the wire
    currentProject = 'proj-A'
    await t2.terminateSession().catch(() => undefined)
    await c2.close().catch(() => undefined)
  })

  it('a disconnect during an approval wait cancels the write', async () => {
    const { c, t } = client()
    await c.connect(t)
    let release: ((v: unknown) => void) | null = null
    uiImpl = (name) =>
      name === 'approve_tool'
        ? new Promise((resolve) => {
            release = resolve
          })
        : Promise.resolve({ ok: true })
    apiCalls.length = 0
    const pending = c
      .callTool({ name: 'manage_method_family', arguments: { action: 'delete', family: 'Scratch' } })
      .catch((e: unknown) => ({
        isError: true,
        content: [{ type: 'text', text: e instanceof Error ? e.message : String(e) }]
      }))
    for (let i = 0; i < 100 && !release; i++) await new Promise((r) => setTimeout(r, 20))
    expect(release).not.toBeNull()
    // The user disconnects the session while its card is still open — then the card is answered.
    expect(await host.disconnect(host.sessions()[0].id)).toBe(true)
    release!({ approved: true })
    // The closed transport may never deliver the refusal to this client (the real client sees a
    // dropped connection); what matters is what the backend did NOT receive.
    await Promise.race([pending, new Promise((r) => setTimeout(r, 1500))])
    expect(apiCalls.some((x) => x.method === 'POST' && x.path === '/api/v1/lcia/family/delete')).toBe(false)
    uiImpl = async () => {
      throw new Error('No window available for the UI action.')
    }
    await c.close().catch(() => undefined)
  })

  it('in "Ask only before deleting", a delete switched off while its question is open does not run', async () => {
    // The tool's own question waits like the approval card does, and must recheck like it after.
    // Before the fix the answer "Delete" still reached the backend.
    const { c, t } = client()
    await c.connect(t)
    expect(host.setApproval(host.sessions()[0].id, 'never')).toBe(true)
    let asked = 0
    uiImpl = async (name) => {
      if (name !== 'ask_user') return { ok: true }
      asked++
      disabled = ['manage_method_family'] // switched off in Settings while the card waits
      return { answers: ['Delete'] }
    }
    apiCalls.length = 0
    const r = await c.callTool({
      name: 'manage_method_family',
      arguments: { action: 'delete', family: 'Scratch' }
    })
    expect(asked).toBe(1)
    expect(r.isError).toBe(true)
    expect((r.content as Array<{ text: string }>)[0].text).toMatch(/switched off/)
    expect(apiCalls.some((x) => x.method === 'POST' && x.path === '/api/v1/lcia/family/delete')).toBe(false)
    disabled = []
    uiImpl = async () => {
      throw new Error('No window available for the UI action.')
    }
    await t.terminateSession()
    await c.close()
  })

  it('removes the endpoint file when stopped, and ends the sessions', async () => {
    const { c, t } = client()
    await c.connect(t)
    expect(host.sessions().length).toBeGreaterThan(0)
    await host.stop()
    expect(existsSync(endpointPath(userData))).toBe(false)
    expect(host.sessions()).toEqual([])
    await c.close().catch(() => undefined)
    url = await host.start() // for afterAll's stop, and to prove a restart works
    expect(readEndpoint(userData)!.url).toBe(url)
  })
})

describe('McpHost: switching off and a new token', () => {
  let dir: string
  let h: McpHost

  beforeAll(async () => {
    dir = mkdtempSync(join(tmpdir(), 'prism-mcp-off-'))
    h = new McpHost({
      version: '0.0.0-test',
      userData: () => dir,
      apiRaw,
      emit: () => {},
      currentModel: async () => 'Shampoo',
      session: {
        ui: () => uiImpl('', {}),
        settings: () => ({ disabledTools: [], preferredBackground: '', eurostatEnabled: true })
      }
    })
  })

  afterAll(async () => {
    await h.stop()
    rmSync(dir, { recursive: true, force: true })
  })

  const initBody = JSON.stringify({
    jsonrpc: '2.0',
    id: 1,
    method: 'initialize',
    params: { protocolVersion: '2025-06-18', capabilities: {}, clientInfo: { name: 'raw', version: '1' } }
  })

  /** One raw keep-alive connection: what it received, and whether the server closed it. */
  function open(port: number): Promise<{ sock: Socket; received: () => string; closed: Promise<void> }> {
    return new Promise((resolve, reject) => {
      let data = ''
      const sock = connect(port, '127.0.0.1')
      const closed = new Promise<void>((r) => sock.once('close', () => r()))
      sock.on('data', (c) => (data += c.toString()))
      sock.on('error', () => undefined)
      sock.once('connect', () => resolve({ sock, received: () => data, closed }))
      sock.once('error', reject)
    })
  }

  const head = (port: number, token: string, length: number): string =>
    `POST /mcp HTTP/1.1\r\nHost: 127.0.0.1:${port}\r\nAuthorization: Bearer ${token}\r\n` +
    `Content-Type: application/json\r\nAccept: application/json, text/event-stream\r\n` +
    `Content-Length: ${length}\r\nConnection: keep-alive\r\n\r\n`

  const within = <T>(p: Promise<T>, ms: number): Promise<T | 'timeout'> =>
    Promise.race([p, new Promise<'timeout'>((r) => setTimeout(() => r('timeout'), ms))])

  it('a request in flight when the server is switched off is not served, and stopping does not wait', async () => {
    await h.start()
    const { url: u, token } = readEndpoint(dir)!
    const port = Number(new URL(u).port)
    const c = await open(port)
    c.sock.write(head(port, token, Buffer.byteLength(initBody)) + initBody.slice(0, 20))
    await new Promise((r) => setTimeout(r, 50))
    expect(await within(h.stop(), 1000)).not.toBe('timeout')
    expect(existsSync(endpointPath(dir))).toBe(false)
    c.sock.write(initBody.slice(20))
    expect(await within(c.closed, 1000)).not.toBe('timeout')
    expect(c.received()).not.toMatch(/HTTP\/1\.1 200/)
    expect(h.sessions()).toEqual([])
  })

  it('a new token ends a kept-alive connection of the old one at once', async () => {
    await h.start()
    const { url: u, token } = readEndpoint(dir)!
    const port = Number(new URL(u).port)
    const c = await open(port)
    c.sock.write(head(port, token, Buffer.byteLength(initBody)) + initBody)
    for (let i = 0; i < 100 && !/\r\n\r\n/.test(c.received()); i++)
      await new Promise((r) => setTimeout(r, 10))
    expect(c.received()).toMatch(/HTTP\/1\.1 200/)
    expect(h.sessions()).toHaveLength(1)
    // A second request of the old token is already on its way when the new token is asked for.
    c.sock.write(head(port, token, Buffer.byteLength(initBody)) + initBody.slice(0, 20))
    await new Promise((r) => setTimeout(r, 50))
    expect(await within(h.regenerateToken(), 1000)).not.toBe('timeout')
    expect(await within(c.closed, 1000)).not.toBe('timeout')
    expect(h.sessions()).toEqual([])
    const fresh = readEndpoint(dir)!
    expect(fresh.token).not.toBe(token)
    // The old token opens nothing on the new listener either.
    const p2 = Number(new URL(fresh.url).port)
    const c2 = await open(p2)
    c2.sock.write(head(p2, token, Buffer.byteLength(initBody)) + initBody)
    for (let i = 0; i < 100 && !/\r\n\r\n/.test(c2.received()); i++)
      await new Promise((r) => setTimeout(r, 10))
    expect(c2.received()).toMatch(/HTTP\/1\.1 401/)
    c2.sock.destroy()
  })

  it('proves the token for a nonce without being given it, and only on the running listener', async () => {
    await h.start()
    const { url: u, token } = readEndpoint(dir)!
    const base = u.replace(/\/mcp$/, '')
    const nonce = 'n'.repeat(32)
    const r = await fetch(`${base}/health/proof?nonce=${nonce}`)
    expect(r.status).toBe(200)
    expect(await r.json()).toEqual({ proof: endpointProof(token, nonce) })
    expect((await fetch(`${base}/health/proof?nonce=short`)).status).toBe(400)
    // Everything else still wants the token.
    expect((await fetch(`${base}/health`)).status).toBe(401)
    await h.stop()
    await expect(fetch(`${base}/health/proof?nonce=${nonce}`)).rejects.toThrow()
  })
})
