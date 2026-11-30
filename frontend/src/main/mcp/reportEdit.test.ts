/**
 * `report_edit` through an external session: what it asks the backend, when it does not ask at all
 * (a chapter somebody in the app is working on), what the window is told afterwards, and what the
 * call log keeps of a call that carried chapter text.
 */
import { afterEach, describe, expect, it } from 'vitest'
import type { ApiRaw } from '../ai/execute'
import { createToolSession } from '../ai/execute'
import { chapterRoute, claimChapters, isClaimed, setEditing } from '../ipc/chapterClaims'
import { McpSession } from './sessions'
import { REPORT_EDIT_DESCRIPTION, REPORT_EDITING_SKILL, editedReport, withoutChapterText } from './reportEdit'
import { MCP_DESCRIPTION_MAX } from './catalog'

interface Sent {
  method: string
  path: string
  body?: unknown
}

const LISTING = {
  reports: [
    {
      id: 'rep-1',
      name: 'Bottle study',
      chapters: [
        { id: 'sec-a', kind: 'lcia', title: 'Life cycle impact assessment' },
        { id: 'sec-b', kind: 'conclusions', title: 'Conclusions' }
      ]
    }
  ]
}
const KEY = chapterRoute('Shampoo', 'rep-1', 'sec-b')

function setup(opts: { reportEdit?: boolean; answer?: Record<string, unknown>; status?: number } = {}) {
  const sent: Sent[] = []
  const refreshed: Array<{ database: string | null; report?: string }> = []
  const settings = {
    disabledTools: [],
    preferredBackground: '',
    eurostatEnabled: false,
    reportEdit: opts.reportEdit
  }
  const apiRaw: ApiRaw = async (method, path, body) => {
    sent.push({ method, path, body })
    if (path === '/api/v1/setup/status') return { status: 200, body: { state: 'idle' } }
    if (path === '/api/v1/report/reading/Shampoo') return { status: 200, body: LISTING }
    if (path.startsWith('/api/v1/report/external/'))
      return {
        status: opts.status ?? 200,
        body: opts.answer ?? { state: 'ready', stored: true, text_version: 'v2', printed: ['New sentence.'] }
      }
    return { status: 404, body: { detail: 'not found' } }
  }
  const cards: Array<Record<string, unknown>> = []
  const session = new McpSession(
    'cccccccc-1111-2222-3333-444444444444',
    {
      apiRaw,
      ui: async (_sid, _client, _db, name, args) => {
        if (name === 'approve_tool') {
          cards.push(args)
          return { approved: true }
        }
        return { ok: true }
      },
      settings: () => settings,
      onChange: () => {},
      onMutated: (database, report) => refreshed.push({ database, report })
    },
    'Shampoo',
    { backgroundDbs: [], libraryDbs: [] },
    'proj-A'
  )
  const writes = (): Sent[] => sent.filter((s) => s.path.startsWith('/api/v1/report/external/'))
  return { session, sent, writes, refreshed, cards, settings, apiRaw }
}

const EDIT = {
  action: 'edit',
  chapter: 'Conclusions',
  replacements: [{ old: 'The bottle causes', new: 'One bottle causes' }],
  text_version: 'v1',
  snapshot_id: 's1'
}

afterEach(() => setEditing(1, null))

describe('report_edit in an external session', () => {
  it('names the report and the chapter by id and sends the change as given', async () => {
    const { session, writes, refreshed } = setup()
    const oc = await session.call('report_edit', EDIT)
    expect(oc.ok && !oc.soft && JSON.parse(oc.result)).toMatchObject({
      stored: true,
      report: { id: 'rep-1' }
    })
    expect(writes()).toEqual([
      {
        method: 'POST',
        path: '/api/v1/report/external/Shampoo/edit',
        body: {
          report: 'rep-1',
          chapter: 'sec-b',
          replacements: EDIT.replacements,
          text_version: 'v1',
          snapshot_id: 's1',
          check_only: false,
          unlinked_numbers: false,
          changes_claims: false
        }
      }
    ])
    // The window reloads the model's views and is told which report to read again.
    expect(refreshed).toEqual([{ database: 'Shampoo', report: 'rep-1' }])
    expect(isClaimed(KEY)).toBe(false)
  })

  it('takes back its own edit through the other route', async () => {
    const { session, writes, refreshed } = setup({
      answer: { state: 'ready', reverted: true, text_version: 'v1' }
    })
    await session.call('report_edit', { action: 'revert', chapter: 'sec-b' })
    expect(writes()).toEqual([
      {
        method: 'POST',
        path: '/api/v1/report/external/Shampoo/revert',
        body: { report: 'rep-1', chapter: 'sec-b' }
      }
    ])
    expect(refreshed).toEqual([{ database: 'Shampoo', report: 'rep-1' }])
  })

  it('does not ask the backend while the author has the chapter open in the editor', async () => {
    const { session, writes, refreshed } = setup()
    setEditing(1, KEY)
    const oc = await session.call('report_edit', EDIT)
    expect(oc.ok && oc.soft).toMatch(/open in the editor.*nothing was changed.*closed the editor/)
    expect(writes()).toEqual([])
    expect(refreshed).toEqual([])
    // Another chapter of the same report is not held up by it.
    const other = await session.call('report_edit', { ...EDIT, chapter: 'lcia' })
    expect(other.ok && !other.soft).toBe(true)
    // …and closing the editor lets the edit through.
    setEditing(1, null)
    expect((await session.call('report_edit', { ...EDIT, check_only: true })).ok).toBe(true)
  })

  it('does not ask the backend while a writer run holds the chapter, and holds it itself meanwhile', async () => {
    const { session, writes } = setup()
    const release = claimChapters([KEY])
    const oc = await session.call('report_edit', EDIT)
    expect(oc.ok && oc.soft).toMatch(
      /own writer is working on the chapter "Conclusions".*read the chapter again/
    )
    expect(writes()).toEqual([])
    release()
    // While the edit is on its way, a writer cannot start on the chapter.
    let duringCall = false
    const slow = setup()
    const original = slow.apiRaw
    const session2 = new McpSession(
      'dddddddd-1111-2222-3333-444444444444',
      {
        apiRaw: async (m, p, b) => {
          if (p.startsWith('/api/v1/report/external/')) duringCall = isClaimed(KEY)
          return original(m, p, b)
        },
        ui: async () => ({ ok: true }),
        settings: () => slow.settings,
        onChange: () => {},
        onMutated: () => {}
      },
      'Shampoo',
      { backgroundDbs: [], libraryDbs: [] },
      'proj-A'
    )
    await session2.call('report_edit', EDIT)
    expect(duringCall).toBe(true)
    expect(isClaimed(KEY)).toBe(false)
  })

  it('passes a refusal on as one and reloads nothing', async () => {
    const refusal = {
      state: 'ready',
      stored: false,
      error: "Not stored: 1 thing in the text breaks the link between the chapter and the report's data.",
      refused: [
        {
          kind: 'literal_number',
          names: ['20.0'],
          candidates: [{ placeholder: '{{hotspots.1.share_text}}', prints: '20.0 %' }]
        }
      ]
    }
    const { session, refreshed } = setup({ answer: refusal })
    const oc = await session.call('report_edit', EDIT)
    expect(oc.ok && oc.soft).toMatch(/Not stored/)
    if (oc.ok)
      expect(JSON.parse(oc.result).refused[0].candidates[0].placeholder).toBe('{{hotspots.1.share_text}}')
    // A write that stored nothing changed nothing: no report for the window to read again.
    expect(refreshed.every((r) => r.report === undefined)).toBe(true)
    const checked = setup({ answer: { state: 'ready', stored: false, would_store: true } })
    await checked.session.call('report_edit', { ...EDIT, check_only: true })
    expect(checked.refreshed.every((r) => r.report === undefined)).toBe(true)
  })

  it('says which chapter or report it could not find, without writing', async () => {
    const { session, writes } = setup()
    const oc = await session.call('report_edit', { ...EDIT, chapter: 'Outlook' })
    expect(oc.ok && oc.soft).toMatch(/No chapter "Outlook".*Conclusions \(sec-b\)/)
    const none = await session.call('report_edit', { ...EDIT, report: 'Other report' })
    expect(none.ok && none.soft).toMatch(/No report "Other report"/)
    expect(writes()).toEqual([])
  })

  it('is a write: no card by default, a card with the replacements when every change is asked about', async () => {
    const quiet = setup()
    await quiet.session.call('report_edit', EDIT)
    expect(quiet.cards).toEqual([])
    const asked = setup()
    asked.session.approval = 'every-write'
    await asked.session.call('report_edit', EDIT)
    expect(asked.cards).toHaveLength(1)
    expect(asked.cards[0]).toMatchObject({ tool: 'report_edit', action: 'edit', effect: 'write' })
    expect((asked.cards[0].args as { replacements: unknown }).replacements).toEqual(EDIT.replacements)
  })

  it('keeps chapter text out of the call log', async () => {
    const { session } = setup()
    await session.call('report_edit', EDIT)
    await session.call('report_edit', {
      action: 'edit',
      chapter: 'sec-b',
      text: 'A whole secret chapter.',
      text_version: 'v1',
      snapshot_id: 's1'
    })
    const [first, second] = session.snapshot().recent
    expect(first.args).not.toContain('bottle causes')
    expect(first.args).toContain('17 → 17 characters')
    expect(second.args).not.toContain('secret')
    expect(second.args).toContain('23 characters')
    expect(first).toMatchObject({ tool: 'report_edit', effect: 'write', ok: true })
  })

  it('is not offered with its switch off, and refused when switched off during a session', async () => {
    const off = setup({ reportEdit: false })
    expect(off.session.catalog.map((t) => t.name)).not.toContain('report_edit')
    expect(off.session.catalog.map((t) => t.name)).toContain('report_read')
    const oc = await off.session.call('report_edit', EDIT)
    expect(oc.ok).toBe(false)
    // Switched off while a session that was offered the tool is running: refused at the next call.
    const live = setup()
    expect(live.session.catalog.map((t) => t.name)).toContain('report_edit')
    live.settings.reportEdit = false
    const refused = await live.session.call('report_edit', EDIT)
    expect(!refused.ok && refused.error).toMatch(
      /switched off \(Settings → AI → MCP\).*Reading reports still works/
    )
    expect(live.writes()).toEqual([])
  })

  it('is not a tool of the in-app chat', async () => {
    const { apiRaw } = setup()
    const chat = createToolSession({ apiRaw, headers: () => ({}), ui: async () => ({}), activeDb: 'Shampoo' })
    const oc = await chat.run('report_edit', EDIT)
    expect(!oc.ok && oc.error).toMatch(/Unknown tool: report_edit/)
  })
})

describe('what leaves report_edit', () => {
  it('fits the description a client does not cut', () => {
    expect(REPORT_EDIT_DESCRIPTION.length).toBeLessThanOrEqual(MCP_DESCRIPTION_MAX)
    expect(REPORT_EDIT_DESCRIPTION).toContain('text_version')
    expect(REPORT_EDIT_DESCRIPTION).toContain('You cannot approve')
    expect(REPORT_EDIT_DESCRIPTION).toContain(`Load the skill "${REPORT_EDITING_SKILL}" (get_skill)`)
  })

  it('reads the changed report off a stored edit and a revert only', () => {
    expect(editedReport(JSON.stringify({ stored: true, report: { id: 'rep-1' } }))).toBe('rep-1')
    expect(editedReport(JSON.stringify({ reverted: true, report: { id: 'rep-1' } }))).toBe('rep-1')
    expect(editedReport(JSON.stringify({ stored: false, report: { id: 'rep-1' } }))).toBeNull()
    expect(editedReport(JSON.stringify({ state: 'computing', report: { id: 'rep-1' } }))).toBeNull()
    expect(editedReport('not json')).toBeNull()
  })

  it('replaces chapter text by its size and leaves everything else', () => {
    expect(
      withoutChapterText({
        action: 'edit',
        chapter: 'lcia',
        text: 'abc',
        replacements: [{ old: 'ab', new: '' }],
        text_version: 'v'
      })
    ).toEqual({
      action: 'edit',
      chapter: 'lcia',
      text: '3 characters',
      replacements: ['2 → 0 characters'],
      text_version: 'v'
    })
  })
})
