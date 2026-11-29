/**
 * `canvas_view` action="open_page": switch the window to a page — and, for the Report page, to one
 * report and one of its chapters, named the way a person names them (title, kind, or an id).
 *
 * The names are resolved here against the model's own reports, so the window is only ever asked for
 * a report and a chapter that exist; what the window then does is select and scroll, nothing more.
 */
import type { ToolCtx } from '../context'
import { S } from '../format'

interface Chapter {
  id: string
  kind: string
  title: string
}
interface Report {
  id: string
  name: string
  chapters: Chapter[]
}

const same = (a: string, b: string): boolean => a.trim().toLowerCase() === b.trim().toLowerCase()
const text = (v: unknown): string => (typeof v === 'string' ? v.trim() : '')

/** The one report a name or id means among a model's reports — or the sentence saying why none. */
export function pickReport(reports: Report[], wanted: string): Report | string {
  const listed = reports.map((r) => `"${r.name || 'untitled'}" (${r.id})`).join(', ')
  if (!reports.length) return 'This model has no report yet — the user creates one on the Report page.'
  if (!wanted)
    return reports.length === 1
      ? reports[0]
      : `This model has ${reports.length} reports; pass "report": ${listed}.`
  const hits = reports.filter((r) => r.id === wanted)
  const named = hits.length ? hits : reports.filter((r) => same(r.name, wanted))
  if (named.length === 1) return named[0]
  return named.length
    ? `Several reports are called "${wanted}"; pass an id: ${listed}.`
    : `No report "${wanted}" in this model. Its reports: ${listed}.`
}

/** The one chapter an id, a kind or a title means in a report — or the sentence saying why none. */
export function pickChapter(report: Report, wanted: string): Chapter | string {
  const listed = report.chapters.map((c) => `${c.title} (${c.id})`).join(', ')
  const hits = report.chapters.filter((c) => c.id === wanted)
  const named = hits.length
    ? hits
    : report.chapters.filter((c) => same(c.kind, wanted) || same(c.title, wanted))
  if (named.length === 1) return named[0]
  return named.length
    ? `"${wanted}" names ${named.length} chapters of this report; pass an id: ${listed}.`
    : `No chapter "${wanted}" in this report. Its chapters: ${listed}.`
}

export async function openPage(a: Record<string, unknown>, ctx: ToolCtx): Promise<string> {
  const page = text(a.page)
  const report = text(a.report)
  const chapter = text(a.chapter)
  if (!report && !chapter) return S(await ctx.ui('open_page', { page }))
  if (page !== 'report')
    return S({ error: '"report" and "chapter" belong to page="report"; leave them out for another page.' })
  const database = ctx.activeDb
  if (!database) return S({ error: 'No model is open, and a report belongs to a model.' })
  const listing = (await ctx.api('GET', `/api/v1/report/reading/${encodeURIComponent(database)}`)) as {
    reports?: Report[]
  }
  const found = pickReport(listing?.reports ?? [], report)
  if (typeof found === 'string') return S({ error: found })
  const at = chapter ? pickChapter(found, chapter) : null
  if (typeof at === 'string') return S({ error: at })
  const shown = await ctx.ui('open_page', {
    page,
    database,
    report: found.id,
    ...(at ? { chapter: at.id } : {})
  })
  if (!shown || typeof shown !== 'object' || 'error' in shown) return S(shown)
  return S({
    ...shown,
    report: { id: found.id, name: found.name },
    ...(at ? { chapter: { id: at.id, title: at.title } } : {})
  })
}
