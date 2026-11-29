/**
 * A revision the author asks for in their own words: "Revise…" in the chapter editor.
 *
 * The same shape as an update (writer/update.ts) — the chapter as it stands, rebased into today's
 * positions, and an answer in exact replacements — with the author's request where an update has the
 * staleness check's changes. The request is carried out and nothing else: the chapter's standing
 * instructions, the facts and the rules of the system message bound it, and a request they rule out is
 * declined with the reason rather than half done. What the writer answers then goes through the gate and
 * the second reader like any write (writer/dialogue.ts), and the author sees the changed sentences before
 * anything is stored.
 *
 * The writer also says whether the change alters what the chapter states. The summary and the
 * conclusions read the chapter again only when it does (engine/report_gate `claims_unchanged`).
 */
import { applyPatch } from './answers'
import { clean, parseRevision } from './text'
import type { EditAnswer, UpdateBrief } from './update'

/** The user turn of a revision, minus the parts it shares with a fresh write (plan, facts, paths). */
export function reviseAssignment(update: UpdateBrief, request: string): string[] {
  return [
    'This chapter is already written. It reads, with its placeholders:',
    '<<<',
    update.text,
    '>>>',
    '',
    "As printed today, with the placeholders filled in from today's numbers:",
    '<<<',
    update.printed,
    '>>>',
    '',
    'The author asks for this change, in their own words:',
    '<<<',
    request,
    '>>>',
    '',
    'Carry out this request and nothing else. Change only the sentences it is about, and keep every other ' +
      'sentence exactly as it is, placeholders included. The rules of your system message, the facts and ' +
      "the author's standing instructions for this chapter above still hold, and the request is carried out " +
      'within them. A figure you add or link is a placeholder from the list above, never digits. Look things ' +
      'up first if the request needs a fact you do not have.',
    'Decline the request when it cannot be carried out within those bounds — it asks for a figure or a fact ' +
      'that the data, the study and your lookups do not give, for numbers typed out as digits, or for ' +
      "something the author's standing instructions rule out. Say in one sentence what stands in the way, " +
      'so the author can act on it.',
    'Reply with JSON only, one of:',
    '{"replacements": [{"old": "<text from the chapter above, verbatim>", "new": "<replacement>"}], ' +
      '"changes_claims": true|false}',
    '{"declined": "<one sentence: what stands in the way of the request>"}',
    '{"chapter": "<the whole revised chapter>", "changes_claims": true|false} — only if the request ' +
      'changes more than about a quarter of the chapter.',
    '"changes_claims" is true when the change alters what the chapter states — a figure it cites, a ' +
      'comparison, a cause, a conclusion, or how certain it is — and false when only the way it is said ' +
      'changes: length, order, tone, or a typed-out number now linked to the same figure.'
  ]
}

/** Read a revision reply against the chapter it was asked about. */
export function readRevise(raw: string, original: string): EditAnswer {
  const text = clean(raw)
  const start = text.indexOf('{')
  const end = text.lastIndexOf('}')
  // Absent or unreadable, the change counts as one that alters what the chapter states: the summary
  // reading a chapter again for nothing costs one check, missing a changed claim costs a wrong summary.
  let changesClaims = true
  if (start >= 0 && end > start) {
    try {
      const parsed = JSON.parse(text.slice(start, end + 1)) as Record<string, unknown>
      if (typeof parsed.declined === 'string' && parsed.declined.trim())
        return { kind: 'declined', why: parsed.declined.trim() }
      if (parsed.changes_claims === false) changesClaims = false
    } catch {
      // not JSON — parseRevision below gives the same answer
    }
  }
  const revision = parseRevision(raw)
  if (!revision)
    return {
      kind: 'refused',
      error:
        'The reply was not one of the three JSON forms. Reply with replacements, {"declined": …} ' +
        'or the whole chapter.'
    }
  const next =
    'chapter' in revision
      ? { ok: true as const, text: clean(revision.chapter) }
      : applyPatch(original, revision.replacements)
  if (!next.ok) return { kind: 'refused', error: next.error }
  if (next.text === clean(original))
    return {
      kind: 'refused',
      error:
        'That answer leaves the chapter exactly as it was. Carry out the request, or decline it with the reason.'
    }
  return { kind: 'edited', text: next.text, changesClaims }
}
