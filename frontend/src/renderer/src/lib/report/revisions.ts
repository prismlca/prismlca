/** The earlier wordings of a chapter, as the "Earlier wording" dialog lists them.
 *
 * The backend keeps the last ten wordings of each chapter, newest first, each with who made it and
 * when it was replaced (engine/report_revisions.py). Putting one back is a text write like any other:
 * the backend recognises the text and restores the pins and the record that wording had.
 */
import type { ChapterRevision, ReportSection } from './model'

/** The wordings the author can go back to: every kept one that is not what the chapter says now. */
export function earlierWordings(section: ReportSection): ChapterRevision[] {
  const now = section.text ?? ''
  return (section.revisions ?? []).filter((r) => r.text.trim() && r.text !== now)
}

const words = (text: string): number => text.split(/\s+/).filter(Boolean).length

/** Who made a wording, in the words the chapter editor uses; empty when it was kept before that was recorded. */
export function revisionMaker(revision: ChapterRevision): string {
  const made = revision.by
  if (!made) return ''
  if (made.by === 'author') return 'by you'
  if (made.by === 'model') return made.name ? `by the assistant (${made.name})` : 'by the assistant'
  return made.name ? `by ${made.name}` : 'by an external agent'
}

/** When a wording was replaced, in local time; empty when the stamp is missing or unreadable. */
export function revisionWhen(revision: ChapterRevision): string {
  const at = revision.at ? new Date(revision.at) : null
  if (!at || Number.isNaN(at.getTime())) return ''
  return at.toLocaleString('en-GB', {
    day: 'numeric',
    month: 'short',
    year: 'numeric',
    hour: '2-digit',
    minute: '2-digit'
  })
}

/** How a wording begins — what tells two apart that were replaced in the same minute by the same hand. */
export function revisionOpening(revision: ChapterRevision, limit = 44): string {
  const flat = revision.text.replace(/\s+/g, ' ').trim()
  if (flat.length <= limit) return flat
  const cut = flat.slice(0, limit)
  return `${cut.slice(0, cut.lastIndexOf(' ') > 20 ? cut.lastIndexOf(' ') : limit)}…`
}

/** One line per wording for the picker: until when it stood, who made it, how long it is, how it begins. */
export function revisionLabel(revision: ChapterRevision): string {
  const n = words(revision.text)
  const when = revisionWhen(revision)
  return [
    when ? `Until ${when}` : '',
    revisionMaker(revision),
    `${n} ${n === 1 ? 'word' : 'words'}`,
    `“${revisionOpening(revision)}”`
  ]
    .filter(Boolean)
    .join(' · ')
}
