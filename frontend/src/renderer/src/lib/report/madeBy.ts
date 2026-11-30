/** Who the chapter's present wording is from, when that is a client outside the app. */
import type { ReportSection } from './model'

/**
 * "Written by ‹client›" for a chapter the client wrote from empty, "Edited by ‹client›" for one it
 * changed — or nothing while the present wording is the author's or a model's the app called.
 *
 * A first text is stamped with one clock reading for both the chapter's origin and its last change;
 * an edit moves only the change.
 */
export function outsideHand(section: ReportSection): string | null {
  const changed = section.changed
  if (changed?.by !== 'client' || !(section.text ?? '').trim()) return null
  const client = changed.name || section.client || 'an external agent'
  const wrote = !section.model && Boolean(section.generated_at) && section.generated_at === changed.at
  return `${wrote ? 'Written' : 'Edited'} by ${client}`
}

/**
 * "Added by ‹client›" for a chapter a client put into the report, while nobody has written it — the
 * reason an empty chapter the author did not add stands in their list. Once it has text, whose text
 * it is says more (`outsideHand`).
 */
export function addedBy(section: ReportSection): string | null {
  const added = section.added
  if (added?.by !== 'client' || (section.text ?? '').trim()) return null
  return `Added by ${added.name || 'an external agent'}`
}

/** What the chapter list says about a client's hand in a chapter: its wording, or that it added it. */
export const outsideLine = (section: ReportSection): string | null => outsideHand(section) ?? addedBy(section)

/**
 * The chapter editor's foot line: whose wording the chapter has and since when — the client's change
 * when it came from outside, otherwise when the chapter was written. Null for a chapter nobody wrote.
 */
export function wordingLine(section: ReportSection): string | null {
  const outside = outsideHand(section)
  if (!outside && !section.source) return null
  const who = outside ?? `Written by ${section.source === 'ai' ? 'the assistant' : 'you'}`
  const at = outside ? section.changed?.at : section.generated_at
  return at ? `${who} · ${localMinute(at)}` : who
}

/**
 * A stored stamp as the author's clock reads it, to the minute. The stamps are UTC; cut off and
 * printed as they are, the foot line was an hour or two off for anybody not living on that clock —
 * beside "Earlier wording", which says the same moment in local time.
 */
export function localMinute(stamp: string): string {
  const at = new Date(stamp)
  if (Number.isNaN(at.getTime())) return stamp.slice(0, 16).replace('T', ' ')
  const two = (n: number): string => String(n).padStart(2, '0')
  return (
    `${at.getFullYear()}-${two(at.getMonth() + 1)}-${two(at.getDate())} ` +
    `${two(at.getHours())}:${two(at.getMinutes())}`
  )
}
