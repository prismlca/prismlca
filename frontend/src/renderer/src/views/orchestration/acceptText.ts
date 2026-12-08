/**
 * What accepting models did, in words — for the review queue and the product panel alike: how many were
 * accepted, and why each other one was not, the first ones listed and the rest counted.
 */
import type { AcceptOutcome } from './reviewApi'

/** What accepting did: how many, and why each other one was not. */
export function acceptText(results: AcceptOutcome[], accepted: number): string[] {
  const all = results.filter((r) => !r.accepted)
  const refused = all.slice(0, REFUSALS_SHOWN)
  const head =
    results.length === 1 && accepted === 1 ? 'Accepted.' : `Accepted ${accepted} of ${results.length}.`
  const more = all.length - refused.length
  return [
    head,
    ...refused.map((r) => r.why ?? 'Not accepted.'),
    ...(more ? [`… and ${more.toLocaleString('en')} more not accepted.`] : [])
  ]
}

/** Refusals an acceptance lists one by one; the rest are counted. */
const REFUSALS_SHOWN = 20
