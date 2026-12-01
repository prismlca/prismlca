/**
 * `report_outline` — an external agent changes which chapters a report has (add, rename, move, take
 * out) and fills its abbreviation list. The backend decides what is allowed and stores
 * (`api/v1/report_outline.py`); this file is what has to be decided in the app's main process before
 * a chapter goes: that nobody in the app is working on it right now, and — for a deletion, which
 * nothing brings back — that the author said yes in the window, on a card that names the chapter and
 * how much text goes with it.
 */
import type { Tool, ToolCtx } from '../ai/tools'
import { S } from '../ai/tools/format'
import { obj, objArr, str } from '../ai/tools/schema'
import { chapterRoute, claimChapters, isEditing } from '../ipc/chapterClaims'
import type { Loss } from './approvalRequest'
import { REPORT_EDITING_SKILL } from './reportEdit'

export const REPORT_OUTLINE_TOOL = 'report_outline'

const enc = encodeURIComponent

const ACTIONS = [
  'add',
  'rename',
  'move',
  'remove',
  'delete',
  'abbreviations',
  'explain_abbreviations'
] as const
type Action = (typeof ACTIONS)[number]

export const REPORT_OUTLINE_DESCRIPTION =
  "Change which chapters a report of this session's model has, and fill its abbreviation list. Chapter TEXT is report_edit's; this tool is for the outline. " +
  'report_read action="list" shows a report\'s chapters, the kinds it lacks (`missing_kinds`) and which chapters an agent added (`added_by`). ' +
  'action="add": `kind` — a kind the report lacks, or "prose" for a free written chapter, which takes a `title` of its own; a report carries one chapter of every other kind. It lands in reading order (a free chapter: behind the conclusions), or `after` the chapter you name. The answer says what comes next: write it with report_edit, or that it is generated. ' +
  'action="rename": `chapter` and `title` (an empty title brings back the standard heading). The chapter\'s text, placeholders and approval stay as they are. ' +
  'action="move": `chapter` and `after` or `before` another chapter. The summary and the abbreviations stay in front. ' +
  'action="remove" takes back a chapter YOU added that has never had text. ' +
  'action="delete" is every other removal, and it cannot be undone — reports keep no undo. The author is asked in the PrismLCA window and it happens only on their yes: call canvas_view action="show" first. Delete only a chapter the user asked you to delete. ' +
  'action="abbreviations" lists the abbreviations the document uses, where each stands, and which have no explanation yet; action="explain_abbreviations" stores `expansions` for them, in the report\'s language — an entry for something the document does not use is dropped. ' +
  "A locked chapter is neither renamed nor taken out; it can still be moved. Chapter settings, figures and captions, additional instructions, the report's own settings, and creating or deleting reports stay the user's. " +
  `Load the skill "${REPORT_EDITING_SKILL}" (get_skill) first.`

/** What a deletion would take, as the backend describes it (`/describe`). */
export interface Deletion {
  report: { id: string; name: string }
  chapter: { id: string; kind: string; title: string }
  characters: number
  /** The version of the chapter's text this description is of. */
  text_version: string
  /** Earlier wordings the chapter keeps ("Earlier wording" in the chapter editor); they go with it. */
  earlier_wordings?: number
  locked?: boolean
  added_by?: string
}

const text = (v: unknown): string => (typeof v === 'string' ? v.trim() : '')

const base = (database: string): string => `/api/v1/report/outline/${enc(database)}`

/** The chapter a removal names, as it stands now — the backend refuses a name that fits nothing. */
async function described(a: Record<string, unknown>, ctx: ToolCtx, database: string): Promise<Deletion> {
  return (await ctx.api('POST', `${base(database)}/describe`, {
    ...(text(a.report) ? { report: text(a.report) } : {}),
    chapter: text(a.chapter)
  })) as Deletion
}

/** Why a chapter cannot go right now because somebody in the app has it in hand; null when free. */
function inHand(database: string, d: Deletion): string | null {
  if (d.locked)
    return `The chapter "${d.chapter.title}" is locked by the author; a locked chapter is not taken out. Tell the user: only they can unlock it, in the app.`
  if (isEditing(chapterRoute(database, d.report.id, d.chapter.id)))
    return `The author has the chapter "${d.chapter.title}" open in the editor in PrismLCA right now, so it was not taken out. Tell the user, and try again once they have closed the editor.`
  return null
}

function amount(d: Deletion): string {
  const n = d.earlier_wordings ?? 0
  const earlier = n ? `${n} earlier wording${n === 1 ? '' : 's'}` : ''
  if (d.characters)
    return `its text (${d.characters.toLocaleString('en-US')} characters)${earlier ? ` and ${earlier}` : ''}`
  return earlier ? `its settings and ${earlier} — it has no text now` : 'its settings — it has no text'
}

/**
 * What an approval was given for: this chapter of this report, under this name, with this text and
 * these earlier wordings. A yes holds for exactly that — a name that has come to mean another
 * chapter, or a text that has changed, is not what the author saw on the card.
 */
const basisOf = (d: Deletion): string =>
  JSON.stringify([d.report.id, d.chapter.id, d.chapter.title, d.text_version, d.earlier_wordings ?? 0])

/** What the author reads before a deletion: on the approval card, or in the tool's own question. */
export function deletionNotice(d: Deletion): Loss {
  const report = d.report.name || 'untitled'
  return {
    basis: basisOf(d),
    target: `chapter "${d.chapter.title}" of report "${report}"`,
    consequence:
      `Deletes the chapter "${d.chapter.title}" from the report "${report}" with ${amount(d)}. ` +
      'Reports keep no undo: what is deleted is gone.'
  }
}

/**
 * The deletion a call asks for, described for the approval card — or the sentence that refuses the
 * call before anybody is asked (no such chapter, locked, open in the editor). Null for every call
 * that is not a deletion.
 */
export async function deletionAsked(
  a: Record<string, unknown>,
  ctx: ToolCtx
): Promise<Loss | { refused: string } | null> {
  if (text(a.action) !== 'delete') return null
  const database = ctx.activeDb
  if (!database || !text(a.chapter)) return null // the tool's own answer says what is missing
  let d: Deletion
  try {
    d = await described(a, ctx, database)
  } catch (e) {
    return { refused: e instanceof Error ? e.message : String(e) }
  }
  const held = inHand(database, d)
  return held ? { refused: held } : deletionNotice(d)
}

async function takeOut(
  action: 'remove' | 'delete',
  a: Record<string, unknown>,
  ctx: ToolCtx,
  database: string
): Promise<string> {
  const d = await described(a, ctx, database)
  const held = inHand(database, d)
  if (held) return S({ error: held })
  let release: () => void
  try {
    release = claimChapters([chapterRoute(database, d.report.id, d.chapter.id)])
  } catch {
    return S({
      error: `PrismLCA's own writer is working on the chapter "${d.chapter.title}" right now, so it was not taken out. Wait for that run to finish, then decide again.`
    })
  }
  try {
    // The author's yes on the card was a yes to the chapter and the text the card named, and to no other.
    if (action === 'delete' && ctx.preApproved && ctx.approvedFor !== basisOf(d))
      return S({
        error: `The chapter "${d.chapter.title}" changed while the author was asked, so nothing was deleted: their answer was about what the card named. If the chapter is still to go, call delete again.`
      })
    // A floor under every approval mode, like deleting a model: a chapter with its text is gone
    // for good, so a person confirms it in the window unless an approval card already did.
    if (action === 'delete' && !ctx.preApproved) {
      const r = await ctx.ui('ask_user', {
        question: `${deletionNotice(d).consequence} Delete it?`,
        options: [{ label: 'Delete' }, { label: 'Cancel' }]
      })
      const answers: string[] = Array.isArray(r?.answers) ? r.answers.map(String) : []
      if (!answers.includes('Delete'))
        return S({
          deleted: false,
          declined:
            'The author declined in PrismLCA; the chapter is as it was. Do not ask again unless the user tells you to.'
        })
      // The question may have waited minutes, and the editor is not held by a claim.
      const since = inHand(database, d)
      if (since) return S({ error: since })
    }
    return S(
      await ctx.api('POST', `${base(database)}/${action}`, {
        report: d.report.id,
        chapter: d.chapter.id,
        text_version: d.text_version
      })
    )
  } finally {
    release()
  }
}

export const reportOutlineTool: Tool = {
  spec: {
    type: 'function',
    function: {
      name: REPORT_OUTLINE_TOOL,
      description: REPORT_OUTLINE_DESCRIPTION,
      parameters: obj(
        {
          action: {
            type: 'string',
            enum: [...ACTIONS],
            description:
              'add | rename | move a chapter; remove one you added that never had text; delete any other (the author is asked); abbreviations lists what the document uses; explain_abbreviations stores explanations.'
          },
          report: str('The report, by id or name. May be left out while the model has exactly one report.'),
          chapter: str('rename, move, remove, delete: the chapter, by id, kind or title.'),
          kind: str(
            'add: the chapter kind — one of the report\'s `missing_kinds` (report_read action="list"), or "prose" for a free written chapter.'
          ),
          title: str(
            'add: the heading (needed for a "prose" chapter; other kinds have a standard heading). rename: the new heading; empty brings back the standard one.'
          ),
          after: str(
            'add, move: the chapter (id, kind or title) this one is to follow. Left out on add, the chapter lands in reading order.'
          ),
          before: str('move: the chapter this one is to stand before — instead of `after`.'),
          expansions: objArr(
            "explain_abbreviations: what each abbreviation stands for, in the report's language.",
            {
              abbreviation: str('As action="abbreviations" lists it.'),
              meaning: str('What it stands for in this document.')
            }
          )
        },
        ['action']
      )
    }
  },
  run: async (a, ctx) => {
    const action = text(a.action) as Action
    if (!ACTIONS.includes(action))
      return S({ error: `Unknown action "${String(a.action ?? '')}". One of: ${ACTIONS.join(' | ')}.` })
    const database = ctx.activeDb
    if (!database)
      return S({
        error:
          'This session has no model open, and reports belong to a model. Open one with canvas_view action="open_model".'
      })
    const report = text(a.report) ? { report: text(a.report) } : {}
    const needsChapter =
      action === 'rename' || action === 'move' || action === 'remove' || action === 'delete'
    if (needsChapter && !text(a.chapter))
      return S({ error: 'Pass "chapter": the chapter\'s id, kind or title, as report_read lists it.' })
    if (action === 'remove' || action === 'delete') return takeOut(action, a, ctx, database)

    let answer: Record<string, unknown>
    if (action === 'add') {
      if (!text(a.kind))
        return S({
          error:
            'Pass "kind": one of the kinds the report lacks (report_read action="list", `missing_kinds`), or "prose" for a free written chapter with a `title`.'
        })
      answer = await ctx.api('POST', `${base(database)}/add`, {
        ...report,
        kind: text(a.kind),
        ...(text(a.title) ? { title: text(a.title) } : {}),
        ...(text(a.after) ? { after: text(a.after) } : {})
      })
    } else if (action === 'rename') {
      if (typeof a.title !== 'string')
        return S({
          error: 'Pass "title": the new heading, or "" for the standard heading of the chapter\'s kind.'
        })
      answer = await ctx.api('POST', `${base(database)}/rename`, {
        ...report,
        chapter: text(a.chapter),
        title: a.title
      })
    } else if (action === 'move') {
      answer = await ctx.api('POST', `${base(database)}/move`, {
        ...report,
        chapter: text(a.chapter),
        ...(text(a.after) ? { after: text(a.after) } : {}),
        ...(text(a.before) ? { before: text(a.before) } : {})
      })
    } else if (action === 'abbreviations') {
      answer = await ctx.api('POST', `${base(database)}/abbreviations`, report)
    } else {
      const pairs = Array.isArray(a.expansions) ? (a.expansions as Array<Record<string, unknown>>) : []
      const expansions = Object.fromEntries(
        pairs
          .map((p) => [text(p?.abbreviation), text(p?.meaning)] as const)
          .filter(([abbreviation]) => abbreviation)
      )
      if (!Object.keys(expansions).length)
        return S({
          error:
            'Pass "expansions": a list of {abbreviation, meaning}, for abbreviations that action="abbreviations" lists.'
        })
      answer = await ctx.api('POST', `${base(database)}/abbreviations`, { ...report, expansions })
    }
    return S(answer)
  }
}

/** The report a stored outline change touched, from the tool's own answer — for the window to read it again. */
export function outlinedReport(result: string): string | null {
  try {
    const body = JSON.parse(result) as Record<string, unknown> & { report?: { id?: unknown } }
    const changed = ['added', 'renamed', 'moved', 'removed', 'deleted', 'stored'].some(
      (k) => body[k] === true
    )
    return changed && typeof body.report?.id === 'string' ? body.report.id : null
  } catch {
    return null
  }
}
