/**
 * `report_read` through an external session: what it asks the backend, that it answers for the
 * session's model only, and that it runs under the same checks as every other tool.
 */
import { describe, expect, it } from 'vitest'
import type { ApiRaw } from '../ai/execute'
import { createToolSession } from '../ai/execute'
import { REPEAT_LIMIT } from '../ai/toolGuards'
import { buildOrientation } from './instructions'
import { McpSession } from './sessions'
import { REPORT_READ_DESCRIPTION, REPORT_READING_SKILL } from './reportRead'
import { REPORT_EDITING_SKILL } from './reportEdit'

interface Sent {
  method: string
  path: string
  body?: unknown
}

const APP_SKILL = {
  id: 'builtin-the-app',
  name: 'PrismLCA, the app around you',
  description: 'The map of the app.',
  content: '- **Report** — the document. **You have no tools here at all.**'
}

function setup(
  activeDb: string | null = 'Shampoo',
  answers: Array<Record<string, unknown>> = [],
  opts: { reportEdit?: boolean; skills?: unknown[] } = {}
) {
  const sent: Sent[] = []
  const queue = [...answers]
  const apiRaw: ApiRaw = async (method, path, body) => {
    sent.push({ method, path, body })
    if (path.startsWith('/api/v1/ai/skills'))
      return { status: 200, body: { skills: opts.skills ?? [APP_SKILL] } }
    if (path.startsWith('/api/v1/study')) return { status: 200, body: {} }
    if (path.startsWith('/api/v1/report/reading/Other'))
      return {
        status: 404,
        body: {
          error: { code: 'report_not_found', message: "No report 'rep-1' for model 'Other'.", hint: '' }
        }
      }
    if (path.startsWith('/api/v1/report/reading/'))
      return { status: 200, body: queue.shift() ?? { state: 'ready', chapters: [] } }
    return { status: 404, body: { detail: 'not found' } }
  }
  const session = new McpSession(
    'bbbbbbbb-1111-2222-3333-444444444444',
    {
      apiRaw,
      ui: async () => ({ ok: true }),
      settings: () => ({
        disabledTools: [],
        preferredBackground: '',
        eurostatEnabled: false,
        reportEdit: opts.reportEdit
      }),
      onChange: () => {},
      onMutated: () => {}
    },
    activeDb,
    { backgroundDbs: [], libraryDbs: [] },
    'proj-A'
  )
  const reading = (): Sent[] => sent.filter((s) => s.path.startsWith('/api/v1/report/reading/'))
  return { session, sent, reading, apiRaw }
}

describe('report_read in an external session', () => {
  it('is offered to the client, after the tools it shares with the chat, as a read-only tool', () => {
    const { session } = setup()
    const def = session.catalog.find((t) => t.name === 'report_read')!
    // The report tools close the list: reading, text, outline.
    expect(session.catalog.at(-3)).toBe(def)
    expect(def.annotations.readOnlyHint).toBe(true)
    expect(def.description).toBe(REPORT_READ_DESCRIPTION)
  })

  it('lists, reads and searches the reports of the session model', async () => {
    const { session, reading } = setup()
    expect((await session.call('report_read', { action: 'list' })).ok).toBe(true)
    await session.call('report_read', { action: 'read', report: 'Bottle study', chapters: ['lcia'] })
    await session.call('report_read', { action: 'find', query: '62.0 %', chapter: 'lcia' })
    await session.call('report_read', { action: 'find', catalogue: true, under: 'results', offset: 200 })
    expect(reading()).toEqual([
      { method: 'GET', path: '/api/v1/report/reading/Shampoo?judged=true', body: undefined },
      {
        method: 'POST',
        path: '/api/v1/report/reading/Shampoo/read',
        body: { report: 'Bottle study', chapters: ['lcia'] }
      },
      {
        method: 'POST',
        path: '/api/v1/report/reading/Shampoo/find',
        body: { report: undefined, query: '62.0 %', chapter: 'lcia', catalogue: false, under: '', offset: 0 }
      },
      {
        method: 'POST',
        path: '/api/v1/report/reading/Shampoo/find',
        body: {
          report: undefined,
          query: '',
          chapter: undefined,
          catalogue: true,
          under: 'results',
          offset: 200
        }
      }
    ])
  })

  it('takes no database: a report of another model is not found through the session', async () => {
    // The schema has no `database`, so a client cannot aim the tool at another model …
    const { session, reading } = setup()
    const aimed = await session.call('report_read', { action: 'read', database: 'Other', report: 'rep-1' })
    expect(reading().every((s) => s.path.startsWith('/api/v1/report/reading/Shampoo'))).toBe(true)
    expect(aimed.ok).toBe(true)
    // … and the backend answers for the model the session is on: an id from elsewhere is unknown there.
    const other = setup('Other')
    const oc = await other.session.call('report_read', { action: 'read', report: 'rep-1' })
    expect(oc.ok && oc.soft).toMatch(/No report 'rep-1' for model 'Other'/)
  })

  it('says what to do when the session has no model, and refuses an unknown action in words', async () => {
    const none = setup(null)
    const oc = await none.session.call('report_read', { action: 'list' })
    expect(oc.ok && oc.soft).toMatch(/no model open.*canvas_view action="open_model"/)
    expect(none.reading()).toHaveLength(0)
    const { session } = setup()
    const bad = await session.call('report_read', { action: 'write' })
    expect(bad.ok && bad.soft).toMatch(/list.*read.*find/)
    const noAction = await session.call('report_read', {})
    expect(noAction.ok && noAction.soft).toMatch(/action/)
  })

  it('may be sent again unchanged while the numbers are computed — the repeat guard lets it through', async () => {
    const computing = { state: 'computing', progress: { elapsed_s: 25 }, next: 'send the same call again' }
    const { session, reading } = setup('Shampoo', Array(REPEAT_LIMIT + 2).fill(computing))
    const args = { action: 'read', chapters: ['lcia'] }
    for (let i = 0; i < REPEAT_LIMIT + 2; i++) {
      const oc = await session.call('report_read', args)
      expect(oc.ok && !oc.soft && JSON.parse(oc.result).state).toBe('computing')
    }
    const done = await session.call('report_read', args)
    expect(done.ok && JSON.parse(done.result).state).toBe('ready')
    expect(reading()).toHaveLength(REPEAT_LIMIT + 3)
  })

  it('counts as a read: no approval card in any mode, and nothing reloads', async () => {
    const { session, sent } = setup()
    session.approval = 'every-write'
    const oc = await session.call('report_read', { action: 'list' })
    expect(oc.ok && oc.mutated).toBe(false)
    // A write would have asked the backend whether an import is running first.
    expect(sent.some((s) => s.path === '/api/v1/setup/status')).toBe(false)
    expect(session.snapshot().recent.at(-1)).toMatchObject({ tool: 'report_read', effect: 'read', ok: true })
  })

  it('is not a tool of the in-app chat', async () => {
    const { apiRaw } = setup()
    const chat = createToolSession({ apiRaw, headers: () => ({}), ui: async () => ({}), activeDb: 'Shampoo' })
    const oc = await chat.run('report_read', { action: 'list' })
    expect(oc.ok).toBe(false)
    if (!oc.ok) expect(oc.error).toMatch(/Unknown tool: report_read/)
  })
})

describe('what an external session is told about reports', () => {
  it('asks for the skills written for external agents, and the chat does not', async () => {
    const { session, sent, apiRaw } = setup()
    await session.call('orientation', {})
    await session.call('get_skill', { name: APP_SKILL.name })
    const asked = sent.filter((s) => s.path.startsWith('/api/v1/ai/skills')).map((s) => s.path)
    expect(asked).toEqual([
      '/api/v1/ai/skills?enabled=true&audience=external',
      '/api/v1/ai/skills?enabled=true&audience=external'
    ])
    const seen: string[] = []
    const chat = createToolSession({
      apiRaw: async (m, p, b) => {
        seen.push(p)
        return apiRaw(m, p, b)
      },
      headers: () => ({}),
      ui: async () => ({}),
      activeDb: 'Shampoo'
    })
    await chat.run('get_skill', { name: APP_SKILL.name })
    expect(seen).toEqual(['/api/v1/ai/skills?enabled=true'])
  })

  it('corrects the app skill, which is written for an assistant without a report tool', async () => {
    const { session } = setup()
    const oc = await session.call('get_skill', { name: APP_SKILL.name })
    expect(oc.ok).toBe(true)
    if (oc.ok) {
      const body = JSON.parse(oc.result) as { reports_in_this_session?: string }
      expect(body.reports_in_this_session).toMatch(/this session can READ reports with `report_read`/)
      expect(body.reports_in_this_session).toMatch(/change or write chapter text with `report_edit`/)
      expect(body.reports_in_this_session).toMatch(/remain the user's/)
    }
  })

  it('says the truth in the orientation: reports can be read, nothing else', async () => {
    const { session } = setup('Shampoo', [], { reportEdit: false })
    const oc = await session.call('orientation', {})
    const text = oc.ok ? oc.result : ''
    expect(text).toContain('You can READ them with `report_read`')
    expect(text).toContain(`load the **${REPORT_READING_SKILL}** skill first`)
    expect(text).toContain('no tool to write, change, approve or render a report')
    expect(text).not.toContain('you have no tool for any of it')
    expect(text).not.toContain('report_edit')
  })

  it('says in the orientation that chapter text can be changed, while the user allows it', async () => {
    const { session } = setup()
    const oc = await session.call('orientation', {})
    const text = oc.ok ? oc.result : ''
    expect(text).toContain('CHANGE the text of a chapter, or write one that has none, with `report_edit`')
    expect(text).toContain(
      `**${REPORT_READING_SKILL}** skill before you read and **${REPORT_EDITING_SKILL}** before you edit`
    )
    // What stays the user's is said with it, and so is the case where nothing is to be changed.
    expect(text).toContain('the report stays a draft until the user approves it in the app')
    expect(text).toContain(
      'Asked to check a chapter, or for your opinion or a proposal: answer, and change nothing.'
    )
    expect(text).toContain('no tool to approve, update or render a report')
  })

  it('lists the editing skill only for a session that is offered the edit', async () => {
    const skill = { ...APP_SKILL, id: 'builtin-report-editing', name: REPORT_EDITING_SKILL }
    const listed = async (reportEdit: boolean): Promise<string> => {
      const { session } = setup('Shampoo', [], { reportEdit, skills: [APP_SKILL, skill] })
      const oc = await session.call('orientation', {})
      return oc.ok ? oc.result : ''
    }
    expect(await listed(true)).toContain(`- **${REPORT_EDITING_SKILL}** — `)
    expect(await listed(false)).not.toContain(REPORT_EDITING_SKILL)
  })

  it('keeps the chat sentence for a catalogue without the tool', () => {
    const text = buildOrientation({ activeDb: 'Shampoo', skills: [] })
    expect(text).toContain('and you have no tool for any of it')
    expect(text).not.toContain('report_read')
  })
})
