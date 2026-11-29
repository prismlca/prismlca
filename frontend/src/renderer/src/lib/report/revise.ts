/**
 * "Revise…" in the chapter editor, the parts that are only rules: when a chapter can be revised, and
 * how the cost estimate reads before the run.
 */
import type { ChapterReview, RevisionEstimate } from '../../../../shared/ipc'
import { openQuestions } from './chapterStatus'
import { WRITABLE, type ReportSection, type StoredReportFull } from './model'
import type { StaleChapter } from './staleness'

/** A chapter whose figures no longer fit is updated first: a revision leaves what went false standing. */
export const NEEDS_UPDATE =
  'A result this chapter cites is gone, or the methods have changed — update it first, then revise the result.'

/**
 * Why this chapter cannot be revised right now, in the author's words — null when it can.
 *
 * The rules a revision keeps: it changes a written chapter and nothing else, so a locked or empty one
 * offers nothing; it leaves what the freshness check found standing, so a chapter that needs an update
 * is updated first; and a question the reader asked the author is answered first, because a revision
 * is read again and the open question would go with the old reading.
 */
export function reviseBlocker(o: {
  section: ReportSection
  stale?: StaleChapter
  answers?: StoredReportFull['answers']
  /** A refused draft is held for the chapter. */
  draft: boolean
  /** A writer is running — this chapter's or a whole run. */
  busy: boolean
}): string | null {
  const { section } = o
  if (!WRITABLE.has(section.kind))
    return 'This chapter is made by PrismLCA, not written — there is no text to revise.'
  if (section.locked) return 'Locked — unlock the chapter to revise it.'
  if (!(section.text ?? '').trim()) return 'Nothing to revise yet — write the chapter first.'
  if (o.busy) return 'A writer is running — wait until it has finished.'
  if (o.draft) return 'A draft the check refused is held for this chapter — store or discard it first.'
  if (o.stale?.remedy === 'rewrite') return NEEDS_UPDATE
  if (openQuestions(section, o.answers).length)
    return 'The reader asked you a question about this chapter — answer it first.'
  return null
}

/** Dollars as the estimate says them: whole cents, and "under a cent" rather than $0.00. */
export function money(dollars: number): string {
  return dollars < 0.01 ? 'under $0.01' : `$${dollars.toFixed(2)}`
}

/** The estimate as one sentence for the dialog. */
export function costLine(e: RevisionEstimate): string {
  const ceiling = e.ceiling > 0 ? ` A run stops at $${e.ceiling} (Settings → AI → Limits).` : ''
  if (!e.cost)
    return (
      `The cost cannot be estimated: no price is known for ${e.unpriced.join(' and ')}. ` +
      `${e.writer} writes, ${e.reader} reads.${ceiling}`
    )
  const { low, typical } = e.cost
  const range =
    typical < 0.01
      ? 'under $0.01'
      : low < 0.01
        ? `up to about ${money(typical)}`
        : money(low) === money(typical)
          ? `about ${money(typical)}`
          : `about ${money(low)} to ${money(typical)}`
  return (
    `Estimated cost: ${range} — ${e.writer} writes, ${e.reader} reads. Lookups or a longer exchange ` +
    `between the two cost more.${ceiling}`
  )
}

/**
 * Why a revision the author had in front of them was not stored, when the report moved while they read
 * it — the backend's own message names the mechanism. Null for any other refusal.
 */
export function storeRefusal(code: string | undefined): string | null {
  if (code === 'report_text_moved')
    return (
      'The chapter was changed while the revision was waiting, so nothing was stored. Run the revision ' +
      'again on the chapter as it is now.'
    )
  if (code === 'report_snapshot_moved')
    return (
      'The numbers changed while the revision was waiting — the model was recalculated or a study ' +
      'setting changed — so nothing was stored. Run it again for today’s numbers.'
    )
  return null
}

const count = (n: number, one: string, many = `${one}s`): string => `${n} ${n === 1 ? one : many}`

/** What the second reader made of the revision, in one sentence under the changed passages. */
export function readingLine(review: ChapterReview | null): string {
  if (!review) return 'No second reader could read this revision — the check alone judged its figures.'
  const open = review.issues.filter((i) => i.status === 'open').length
  const settled = review.issues.length - open
  const points = review.issues.length
    ? `${count(settled, 'point')} settled, ${open} still open — kept with the chapter for you`
    : 'nothing to object to'
  const questions = review.questions.length
    ? `, and ${count(review.questions.length, 'question')} for you`
    : ''
  return `Read by ${review.reviewer}: ${points}${questions}.`
}
