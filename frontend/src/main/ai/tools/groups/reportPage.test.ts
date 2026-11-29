import { describe, expect, it } from 'vitest'
import type { ToolCtx } from '../context'
import { TOOL_BY_NAME } from '../registry'
import { openPage, pickChapter, pickReport } from './reportPage'

const REPORT = {
  id: 'rep-1',
  name: 'Bottle study',
  chapters: [
    { id: 'sec-a', kind: 'lcia', title: 'Life cycle impact assessment' },
    { id: 'sec-b', kind: 'prose', title: 'Interpretation' },
    { id: 'sec-c', kind: 'prose', title: 'Outlook' }
  ]
}

function ctxWith(reports: unknown[], activeDb: string | null = 'Shampoo') {
  const asked: string[] = []
  const shown: Array<Record<string, unknown>> = []
  const ctx = {
    activeDb,
    api: async (_m: string, path: string) => {
      asked.push(path)
      return { reports }
    },
    ui: async (_name: string, args: Record<string, unknown>) => {
      shown.push(args)
      return { ok: true, view: args.page }
    }
  } as unknown as ToolCtx
  return { ctx, asked, shown }
}

describe('canvas_view open_page', () => {
  it('opens a plain page without asking the backend anything', async () => {
    const { ctx, asked, shown } = ctxWith([REPORT])
    expect(JSON.parse(await openPage({ page: 'results' }, ctx))).toEqual({ ok: true, view: 'results' })
    expect(asked).toEqual([])
    expect(shown).toEqual([{ page: 'results' }])
  })

  it('opens the report page at a chapter named by title, kind or id', async () => {
    for (const chapter of ['Life cycle impact assessment', 'lcia', 'LCIA', 'sec-a']) {
      const { ctx, asked, shown } = ctxWith([REPORT])
      const answer = JSON.parse(await openPage({ page: 'report', chapter }, ctx))
      expect(asked).toEqual(['/api/v1/report/reading/Shampoo'])
      expect(shown).toEqual([{ page: 'report', database: 'Shampoo', report: 'rep-1', chapter: 'sec-a' }])
      expect(answer).toEqual({
        ok: true,
        view: 'report',
        report: { id: 'rep-1', name: 'Bottle study' },
        chapter: { id: 'sec-a', title: 'Life cycle impact assessment' }
      })
    }
  })

  it('selects a report by name without a chapter', async () => {
    const { ctx, shown } = ctxWith([REPORT, { id: 'rep-2', name: 'Second', chapters: [] }])
    await openPage({ page: 'report', report: 'second' }, ctx)
    expect(shown).toEqual([{ page: 'report', database: 'Shampoo', report: 'rep-2' }])
  })

  it('names the choices instead of guessing, and shows nothing then', async () => {
    const two = ctxWith([REPORT, { id: 'rep-2', name: 'Second', chapters: [] }])
    expect(JSON.parse(await openPage({ page: 'report', chapter: 'lcia' }, two.ctx)).error).toMatch(
      /2 reports; pass "report": "Bottle study" \(rep-1\), "Second" \(rep-2\)/
    )
    const one = ctxWith([REPORT])
    // Two free chapters share the kind `prose`: the kind alone does not say which.
    expect(JSON.parse(await openPage({ page: 'report', chapter: 'prose' }, one.ctx)).error).toMatch(
      /names 2 chapters.*Interpretation \(sec-b\), Outlook \(sec-c\)/
    )
    expect(JSON.parse(await openPage({ page: 'report', chapter: 'nope' }, one.ctx)).error).toMatch(
      /No chapter "nope"/
    )
    expect(JSON.parse(await openPage({ page: 'results', chapter: 'lcia' }, one.ctx)).error).toMatch(
      /belong to page="report"/
    )
    const none = ctxWith([])
    expect(JSON.parse(await openPage({ page: 'report', chapter: 'lcia' }, none.ctx)).error).toMatch(
      /no report yet/
    )
    expect([...two.shown, ...one.shown, ...none.shown]).toEqual([])
  })

  it('passes on what the window answers when it cannot show the report', async () => {
    const { ctx } = ctxWith([REPORT])
    ;(ctx as { ui: unknown }).ui = async () => ({ error: 'The window shows the model "Other".' })
    expect(JSON.parse(await openPage({ page: 'report', chapter: 'lcia' }, ctx))).toEqual({
      error: 'The window shows the model "Other".'
    })
  })

  it('finds a report by id before a name, and says so when a name is taken twice', () => {
    const twins = [REPORT, { ...REPORT, id: 'rep-9' }]
    expect(pickReport(twins, 'rep-9')).toMatchObject({ id: 'rep-9' })
    expect(pickReport(twins, 'Bottle study')).toMatch(/Several reports are called/)
    expect(pickChapter(REPORT, 'sec-c')).toMatchObject({ title: 'Outlook' })
  })

  it('is described where both the chat and an external client read it', () => {
    const f = TOOL_BY_NAME.canvas_view.spec.function
    expect(f.description).toContain('with page="report", chapter')
    expect(f.parameters).toHaveProperty('properties.chapter')
    expect(f.parameters).toHaveProperty('properties.report')
    // The chat has no tool that lists chapter ids: the description must work with a title alone.
    expect(JSON.stringify(f.parameters)).not.toContain('report_read')
    expect(f.description).not.toContain('report_read')
  })
})
