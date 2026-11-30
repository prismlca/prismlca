/**
 * `report_edit` — an external agent changes the text of a report chapter, or writes one that has none,
 * and takes its own last edit back. The backend judges and stores (`api/v1/report_external.py`); this
 * file is what has to be decided in the app's main process before the request goes out: which report
 * and chapter the caller means, and that nobody in the app is working on that chapter right now — a
 * writer run, or the author with the chapter open in the editor, whose typing no store check can see.
 */
import type { Tool, ToolCtx } from '../ai/tools'
import { S } from '../ai/tools/format'
import { pickChapter, pickReport } from '../ai/tools/groups/reportPage'
import { bool, obj, str } from '../ai/tools/schema'
import { chapterRoute, claimChapters, isEditing } from '../ipc/chapterClaims'

export const REPORT_EDIT_TOOL = 'report_edit'

const enc = encodeURIComponent

/** The skill that explains the edit — named in the description and offered with the tool. */
export const REPORT_EDITING_SKILL = 'Editing a report chapter'

export const REPORT_EDIT_DESCRIPTION =
  'Change the text of a report chapter of this session\'s model, or write a chapter that has none. Read the chapter first (report_read action="read"): an edit names the `text_version` and `snapshot_id` that read returned. ' +
  'action="edit": pass `replacements` — exact {old, new} pairs on the chapter\'s SOURCE as report_read returned it (`text`, with its placeholders, in today\'s positions; each `old` must stand exactly once) — or `text`, the whole chapter (the only form for a chapter without text). ' +
  "It is stored only if the link between the text and the report's data holds: every placeholder resolves, every {{ref:…}} points at something the report prints, units fit, and no computed number is typed. What breaks it comes back under `refused`, each with how to put it right (a typed number with the placeholders that print it): fix that and send the edit again. Remarks on wording come back as `hints`; they do not block — weigh them. " +
  'check_only=true judges without storing. unlinked_numbers=true only when a number truly has no placeholder: it is left as an open point for the author. changes_claims=true when the edit changes what the chapter says (a finding, a ranking, a conclusion) and not only how: the summary and the conclusions are then asked to check their wording. ' +
  "A stored chapter is marked as written or edited by you, and the author has to approve it in the app before the report exports as final. You cannot approve, clear a warning, or change a chapter that is locked, generated, open in the author's editor, being written, waiting on a question to the author, or in need of an update. " +
  'action="revert" takes back your own last edit of a chapter while nobody has changed it since. ' +
  "Write in the report's language, to the chapter's `brief`. " +
  `Load the skill "${REPORT_EDITING_SKILL}" (get_skill) before your first edit.`

interface Listed {
  reports?: Array<{ id: string; name: string; chapters: Array<{ id: string; kind: string; title: string }> }>
}

/** The report and the chapter a call means, or the sentence that says why none. */
async function target(
  a: Record<string, unknown>,
  ctx: ToolCtx
): Promise<{ database: string; report: string; chapter: string; title: string } | string> {
  const database = ctx.activeDb
  if (!database)
    return 'This session has no model open, and reports belong to a model. Open one with canvas_view action="open_model".'
  const chapter = typeof a.chapter === 'string' ? a.chapter.trim() : ''
  if (!chapter) return 'Pass "chapter": the chapter\'s id, kind or title, as report_read lists it.'
  const listing = (await ctx.api('GET', `/api/v1/report/reading/${enc(database)}`)) as Listed
  const report = pickReport(listing?.reports ?? [], typeof a.report === 'string' ? a.report.trim() : '')
  if (typeof report === 'string') return report
  const found = pickChapter(report, chapter)
  if (typeof found === 'string') return found
  return { database, report: report.id, chapter: found.id, title: found.title }
}

export const reportEditTool: Tool = {
  spec: {
    type: 'function',
    function: {
      name: REPORT_EDIT_TOOL,
      description: REPORT_EDIT_DESCRIPTION,
      parameters: obj(
        {
          action: {
            type: 'string',
            enum: ['edit', 'revert'],
            description: 'edit changes or writes a chapter; revert takes back your own last edit of it.'
          },
          report: str('The report, by id or name. May be left out while the model has exactly one report.'),
          chapter: str('The chapter, by id, kind or title.'),
          replacements: {
            type: 'array',
            description:
              "edit: exact replacements in the chapter's source text, applied in order. Copy `old` from report_read's `text` (not from `printed`), long enough to stand exactly once.",
            items: {
              type: 'object',
              properties: {
                old: str('Text as it stands in the source, placeholders included.'),
                new: str('What takes its place; empty removes it.')
              },
              required: ['old', 'new']
            }
          },
          text: str(
            'edit: the whole new chapter text instead of replacements — required for a chapter without text.'
          ),
          text_version: str("edit: the chapter's `text_version` from report_read."),
          snapshot_id: str('edit: the `snapshot_id` from the same report_read answer.'),
          check_only: bool('edit: true judges the change and stores nothing.'),
          unlinked_numbers: bool(
            'edit: true states that the typed numbers you leave have no placeholder; each becomes an open point for the author instead of a refusal. Not a way round linking a number that has one.'
          ),
          changes_claims: bool(
            'edit: true when the change alters what the chapter claims, false (default) for a change of wording or form.'
          )
        },
        ['action', 'chapter']
      )
    }
  },
  run: async (a, ctx) => {
    const action = String(a.action ?? '')
    if (action !== 'edit' && action !== 'revert')
      return S({ error: `Unknown action "${action}". One of: edit | revert.` })
    const at = await target(a, ctx)
    if (typeof at === 'string') return S({ error: at })
    const key = chapterRoute(at.database, at.report, at.chapter)
    if (isEditing(key))
      return S({
        error:
          `The author has the chapter "${at.title}" open in the editor in PrismLCA right now, so nothing was changed: ` +
          'a change from outside would land under what they are typing. Tell the user, and try again once they have closed the editor.'
      })
    let release: () => void
    try {
      release = claimChapters([key])
    } catch {
      return S({
        error: `PrismLCA's own writer is working on the chapter "${at.title}" right now, so nothing was changed. Wait for that run to finish, read the chapter again, then redo the change.`
      })
    }
    try {
      const base = `/api/v1/report/external/${enc(at.database)}`
      const answer =
        action === 'revert'
          ? await ctx.api('POST', `${base}/revert`, { report: at.report, chapter: at.chapter })
          : await ctx.api('POST', `${base}/edit`, {
              report: at.report,
              chapter: at.chapter,
              ...(Array.isArray(a.replacements) && a.replacements.length
                ? { replacements: a.replacements }
                : {}),
              ...(typeof a.text === 'string' ? { text: a.text } : {}),
              text_version: a.text_version,
              snapshot_id: a.snapshot_id,
              check_only: a.check_only === true,
              unlinked_numbers: a.unlinked_numbers === true,
              changes_claims: a.changes_claims === true
            })
      return S({ ...answer, report: { id: at.report } })
    } finally {
      release()
    }
  }
}

/** The report a stored edit changed, from the tool's own answer — for the window to read it again. */
export function editedReport(result: string): string | null {
  try {
    const body = JSON.parse(result) as { stored?: unknown; reverted?: unknown; report?: { id?: unknown } }
    const changed = body.stored === true || body.reverted === true
    return changed && typeof body.report?.id === 'string' ? body.report.id : null
  } catch {
    return null
  }
}

/**
 * The arguments of a call as the call log may show them: an edit carries chapter text, and the log is
 * a trail of what was done, never a copy of the document. Sizes instead.
 */
export function withoutChapterText(args: Record<string, unknown>): Record<string, unknown> {
  const out: Record<string, unknown> = { ...args }
  if (typeof out.text === 'string') out.text = `${out.text.length} characters`
  if (Array.isArray(out.replacements))
    out.replacements = out.replacements.map((r) => {
      const pair = (r ?? {}) as { old?: unknown; new?: unknown }
      return `${String(pair.old ?? '').length} → ${String(pair.new ?? '').length} characters`
    })
  return out
}
