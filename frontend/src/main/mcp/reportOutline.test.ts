/**
 * `report_outline` through an external session: what it asks the backend, which removal asks the
 * author first and what the card says, when it does not ask at all (a chapter somebody in the app
 * has in hand), and what the window is told afterwards.
 */
import { afterEach, describe, expect, it } from 'vitest'
import type { ApiRaw } from '../ai/execute'
import { effectOf, toolAnnotations } from '../ai/tools/effects'
import { chapterRoute, claimChapters, isClaimed, setEditing } from '../ipc/chapterClaims'
import { MCP_DESCRIPTION_MAX } from './catalog'
import { REPORT_WRITING_TOOLS } from './ownTools'
import { REPORT_EDITING_SKILL } from './reportEdit'
import { REPORT_OUTLINE_DESCRIPTION, deletionNotice, outlinedReport } from './reportOutline'
import { McpSession } from './sessions'

interface Sent {
  method: string
  path: string
  body?: unknown
}

const DESCRIBED = {
  report: { id: 'rep-1', name: 'Bottle study' },
  chapter: { id: 'sec-b', kind: 'prose', title: 'Interpretation' },
  characters: 1240,
  text_version: 'tv-1'
}
const KEY = chapterRoute('Shampoo', 'rep-1', 'sec-b')
const OUTLINE = '/api/v1/report/outline/Shampoo'

function setup(
  opts: {
    reportEdit?: boolean
    described?: Record<string, unknown> | { status: number; body: unknown }
    /** What the chapter looks like from the second look on — it changed while somebody was asked. */
    describedLater?: Record<string, unknown>
    answers?: string[]
    /** Something that happens in the app while the question waits for its answer. */
    whileAsked?: () => void
    approve?: boolean
  } = {}
) {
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
    if (path === `${OUTLINE}/describe`) {
      const looks = sent.filter((s) => s.path === path).length
      const d = looks > 1 && opts.describedLater ? opts.describedLater : opts.described
      return d && 'status' in d
        ? (d as { status: number; body: unknown })
        : { status: 200, body: d ?? DESCRIBED }
    }
    if (path.startsWith(`${OUTLINE}/`)) {
      const action = path.slice(OUTLINE.length + 1)
      const done: Record<string, string> = {
        add: 'added',
        rename: 'renamed',
        move: 'moved',
        remove: 'removed',
        delete: 'deleted'
      }
      const reading = action === 'abbreviations' && !(body as { expansions?: unknown })?.expansions
      return {
        status: 200,
        body: {
          ...(reading ? { state: 'ready', unexplained: ['PEF'] } : { [done[action] ?? 'stored']: true }),
          report: { id: 'rep-1' }
        }
      }
    }
    return { status: 404, body: { detail: 'not found' } }
  }
  const cards: Array<Record<string, unknown>> = []
  const questions: Array<Record<string, unknown>> = []
  const session = new McpSession(
    'cccccccc-1111-2222-3333-444444444444',
    {
      apiRaw,
      ui: async (_sid, _client, _db, name, args) => {
        if (name === 'approve_tool') {
          cards.push(args)
          return { approved: opts.approve !== false }
        }
        if (name === 'ask_user') {
          questions.push(args)
          opts.whileAsked?.()
          return { answers: opts.answers ?? ['Delete'] }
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
  const writes = (): Sent[] =>
    sent.filter((s) => s.path.startsWith(`${OUTLINE}/`) && !s.path.endsWith('/describe'))
  return { session, sent, writes, refreshed, cards, questions, settings }
}

afterEach(() => setEditing(1, null))

describe('report_outline in an external session', () => {
  it('sends an addition, a rename and a move as given, and tells the window which report changed', async () => {
    const { session, writes, refreshed, cards } = setup()
    await session.call('report_outline', {
      action: 'add',
      kind: 'prose',
      title: ' Outlook ',
      after: 'contribution'
    })
    await session.call('report_outline', { action: 'rename', chapter: 'lcia', title: '' })
    await session.call('report_outline', {
      action: 'move',
      report: 'Bottle study',
      chapter: 'sec-b',
      before: 'lcia'
    })
    expect(writes()).toEqual([
      {
        method: 'POST',
        path: `${OUTLINE}/add`,
        body: { kind: 'prose', title: 'Outlook', after: 'contribution' }
      },
      { method: 'POST', path: `${OUTLINE}/rename`, body: { chapter: 'lcia', title: '' } },
      {
        method: 'POST',
        path: `${OUTLINE}/move`,
        body: { report: 'Bottle study', chapter: 'sec-b', before: 'lcia' }
      }
    ])
    expect(refreshed).toEqual(Array(3).fill({ database: 'Shampoo', report: 'rep-1' }))
    // Writes that the opposite call takes back: no card in the default mode.
    expect(cards).toEqual([])
  })

  it('says what a call is missing without asking the backend', async () => {
    const { session, writes } = setup()
    const soft = async (args: Record<string, unknown>): Promise<string | false | undefined> => {
      const oc = await session.call('report_outline', args)
      return oc.ok && oc.soft
    }
    expect(await soft({ action: 'add' })).toMatch(/Pass "kind".*missing_kinds.*"prose"/)
    expect(await soft({ action: 'rename', chapter: 'lcia' })).toMatch(/Pass "title"/)
    expect(await soft({ action: 'move' })).toMatch(/Pass "chapter"/)
    expect(await soft({ action: 'explain_abbreviations', expansions: [] })).toMatch(/Pass "expansions"/)
    expect(writes()).toEqual([])
  })

  it('removes a chapter of its own without a card or a question', async () => {
    const { session, writes, cards, questions, refreshed } = setup({
      described: { ...DESCRIBED, characters: 0, added_by: 'Codex' }
    })
    const oc = await session.call('report_outline', { action: 'remove', chapter: 'Interpretation' })
    expect(oc.ok && !oc.soft && JSON.parse(oc.result)).toMatchObject({ removed: true })
    expect(writes()).toEqual([
      {
        method: 'POST',
        path: `${OUTLINE}/remove`,
        body: { report: 'rep-1', chapter: 'sec-b', text_version: 'tv-1' }
      }
    ])
    expect([cards, questions]).toEqual([[], []])
    expect(refreshed).toEqual([{ database: 'Shampoo', report: 'rep-1' }])
    expect(isClaimed(KEY)).toBe(false)
  })

  it('deletes only on the author’s yes, on a card that names the chapter and how much text goes', async () => {
    const { session, writes, cards, questions } = setup()
    const oc = await session.call('report_outline', { action: 'delete', chapter: 'Interpretation' })
    expect(cards).toHaveLength(1)
    expect(cards[0]).toMatchObject({
      tool: 'report_outline',
      action: 'delete',
      effect: 'irreversible',
      target: 'chapter "Interpretation" of report "Bottle study"',
      consequence:
        'Deletes the chapter "Interpretation" from the report "Bottle study" with its text (1,240 characters). ' +
        'Reports keep no undo: what is deleted is gone.'
    })
    // One confirmation, not two: the card stands for the tool's own question.
    expect(questions).toEqual([])
    expect(oc.ok && !oc.soft && JSON.parse(oc.result)).toMatchObject({ deleted: true })
    expect(writes()).toEqual([
      {
        method: 'POST',
        path: `${OUTLINE}/delete`,
        body: { report: 'rep-1', chapter: 'sec-b', text_version: 'tv-1' }
      }
    ])
  })

  it('deletes nothing when the text changed while the author was asked', async () => {
    // The card named 1,240 characters; a writer stored another text before the author answered.
    const { session, writes, cards } = setup({
      describedLater: { ...DESCRIBED, characters: 2100, text_version: 'tv-2' }
    })
    const oc = await session.call('report_outline', { action: 'delete', chapter: 'Interpretation' })
    expect(cards).toHaveLength(1)
    expect(oc.ok && oc.soft).toMatch(/changed while the author was asked, so nothing was deleted/)
    expect(writes()).toEqual([])
  })

  it('deletes nothing when the name on the card has come to mean another chapter', async () => {
    // Two empty chapters have the same text version; a rename meanwhile hands the name to the other one.
    const { session, writes } = setup({
      described: { ...DESCRIBED, characters: 0 },
      describedLater: { ...DESCRIBED, characters: 0, chapter: { ...DESCRIBED.chapter, id: 'sec-z' } }
    })
    const oc = await session.call('report_outline', { action: 'delete', chapter: 'Interpretation' })
    expect(oc.ok && oc.soft).toMatch(/changed while the author was asked, so nothing was deleted/)
    expect(writes()).toEqual([])
  })

  it('deletes nothing when the author opened the chapter while the question waited', async () => {
    const { session, writes, questions } = setup({ whileAsked: () => setEditing(1, KEY) })
    session.approval = 'never'
    const oc = await session.call('report_outline', { action: 'delete', chapter: 'Interpretation' })
    expect(questions).toHaveLength(1)
    expect(oc.ok && oc.soft).toMatch(/open in the editor.*not taken out/)
    expect(writes()).toEqual([])
    expect(isClaimed(KEY)).toBe(false)
  })

  it('deletes nothing when the author declines the card', async () => {
    const { session, writes, refreshed } = setup({ approve: false })
    const oc = await session.call('report_outline', { action: 'delete', chapter: 'Interpretation' })
    expect(!oc.ok && oc.error).toMatch(/Declined by the user/)
    expect(writes()).toEqual([])
    expect(refreshed).toEqual([])
  })

  it('asks the author itself where no approval card is shown', async () => {
    const yes = setup()
    yes.session.approval = 'never'
    await yes.session.call('report_outline', { action: 'delete', chapter: 'Interpretation' })
    expect(yes.cards).toEqual([])
    expect(yes.questions).toHaveLength(1)
    expect(yes.questions[0].question).toMatch(
      /Deletes the chapter "Interpretation" .* \(1,240 characters\)\. Reports keep no undo.* Delete it\?/
    )
    expect(yes.writes()).toHaveLength(1)

    const no = setup({ answers: ['Cancel'] })
    no.session.approval = 'never'
    const oc = await no.session.call('report_outline', { action: 'delete', chapter: 'Interpretation' })
    expect(oc.ok && JSON.parse(oc.result)).toMatchObject({ deleted: false })
    expect(oc.ok && oc.result).toMatch(/declined.*Do not ask again/)
    expect(no.writes()).toEqual([])
    // No report is named to the window: nothing of it changed.
    expect(no.refreshed.filter((r) => r.report)).toEqual([])
    expect(isClaimed(KEY)).toBe(false)
  })

  it('refuses a deletion that cannot happen before anybody is asked', async () => {
    const locked = setup({ described: { ...DESCRIBED, locked: true } })
    const a = await locked.session.call('report_outline', { action: 'delete', chapter: 'Interpretation' })
    expect(!a.ok && a.error).toMatch(/locked by the author/)

    const open = setup()
    setEditing(1, KEY)
    const b = await open.session.call('report_outline', { action: 'delete', chapter: 'Interpretation' })
    expect(!b.ok && b.error).toMatch(/open in the editor.*not taken out/)

    const gone = setup({
      described: {
        status: 404,
        body: { error: { code: 'report_section_not_found', message: "No chapter 'Outlook' in this report." } }
      }
    })
    const c = await gone.session.call('report_outline', { action: 'delete', chapter: 'Outlook' })
    expect(!c.ok && c.error).toMatch(/No chapter 'Outlook'/)

    for (const s of [locked, open, gone]) {
      expect(s.cards).toEqual([])
      expect(s.writes()).toEqual([])
    }
  })

  it('takes nothing out while the author or a writer has the chapter in hand', async () => {
    const { session, writes } = setup({ described: { ...DESCRIBED, characters: 0 } })
    setEditing(1, KEY)
    const open = await session.call('report_outline', { action: 'remove', chapter: 'sec-b' })
    expect(open.ok && open.soft).toMatch(/open in the editor/)
    setEditing(1, null)
    const release = claimChapters([KEY])
    const busy = await session.call('report_outline', { action: 'remove', chapter: 'sec-b' })
    expect(busy.ok && busy.soft).toMatch(/own writer is working on the chapter "Interpretation"/)
    release()
    expect(writes()).toEqual([])
  })

  it('reads the abbreviations without a write and stores explanations as a map', async () => {
    const { session, writes, refreshed } = setup()
    const listed = await session.call('report_outline', { action: 'abbreviations' })
    expect(listed.ok && JSON.parse(listed.result)).toMatchObject({ unexplained: ['PEF'] })
    expect(refreshed).toEqual([])
    await session.call('report_outline', {
      action: 'explain_abbreviations',
      expansions: [
        { abbreviation: 'PEF', meaning: 'Product Environmental Footprint' },
        { abbreviation: ' ', meaning: 'nothing' }
      ]
    })
    expect(writes()[1]).toEqual({
      method: 'POST',
      path: `${OUTLINE}/abbreviations`,
      body: { expansions: { PEF: 'Product Environmental Footprint' } }
    })
    expect(refreshed).toEqual([{ database: 'Shampoo', report: 'rep-1' }])
  })

  it('sits behind the switch for writing report text, with report_edit', async () => {
    expect([...REPORT_WRITING_TOOLS]).toEqual(['report_edit', 'report_outline'])
    const off = setup({ reportEdit: false })
    expect(off.session.catalog.map((t) => t.name)).not.toContain('report_outline')
    expect(off.session.catalog.map((t) => t.name)).toContain('report_read')
    const live = setup()
    expect(live.session.catalog.map((t) => t.name)).toContain('report_outline')
    live.settings.reportEdit = false
    const refused = await live.session.call('report_outline', { action: 'add', kind: 'prose', title: 'X' })
    expect(!refused.ok && refused.error).toMatch(/switched off \(Settings → AI → MCP\)/)
    expect(live.writes()).toEqual([])
  })

  it('declares each operation for what it does', () => {
    const effect = (action: string): string => effectOf('report_outline', { action })
    expect(['add', 'rename', 'move', 'remove', 'explain_abbreviations'].map(effect)).toEqual(
      Array(5).fill('write')
    )
    expect(effect('abbreviations')).toBe('read')
    expect(effect('delete')).toBe('irreversible')
    // An operation nobody declared fails closed.
    expect(effect('lock')).toBe('irreversible')
    expect(toolAnnotations('report_outline')).toMatchObject({ readOnlyHint: false, destructiveHint: true })
    // The text tool is not tainted by the outline's one deletion.
    expect(toolAnnotations('report_edit').destructiveHint).toBe(false)
  })

  it('has a description a client does not cut, naming the skill and what a deletion costs', () => {
    expect(REPORT_OUTLINE_DESCRIPTION.length).toBeLessThanOrEqual(MCP_DESCRIPTION_MAX)
    expect(REPORT_OUTLINE_DESCRIPTION).toContain(`"${REPORT_EDITING_SKILL}"`)
    expect(REPORT_OUTLINE_DESCRIPTION).toMatch(/cannot be undone.*asked in the PrismLCA window/)
  })

  it('names an empty chapter’s loss for what it is, and reads the changed report off an answer', () => {
    expect(deletionNotice({ ...DESCRIBED, characters: 0 }).consequence).toContain(
      'with its settings — it has no text'
    )
    // Wordings the chapter keeps go with it, and the card says so — also where the chapter is empty now.
    expect(deletionNotice({ ...DESCRIBED, earlier_wordings: 2 }).consequence).toContain(
      'with its text (1,240 characters) and 2 earlier wordings.'
    )
    expect(deletionNotice({ ...DESCRIBED, characters: 0, earlier_wordings: 1 }).consequence).toContain(
      'with its settings and 1 earlier wording — it has no text now.'
    )
    expect(outlinedReport('{"moved":true,"report":{"id":"rep-1"}}')).toBe('rep-1')
    expect(outlinedReport('{"deleted":false,"report":{"id":"rep-1"}}')).toBeNull()
    expect(outlinedReport('{"state":"ready","unexplained":[],"report":{"id":"rep-1"}}')).toBeNull()
    expect(outlinedReport('not json')).toBeNull()
  })
})
