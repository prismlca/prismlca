/**
 * What a re-review is told about the review before it: the latest review THIS chat ran on the model,
 * its findings, the outcome the assistant recorded for each (fixed / rejected / open), and whether the
 * model has been edited since — the PREVIOUS REVIEW section of the dossier.
 *
 * Without it a second review starts from zero: in one run three reviews in a row opened with the same
 * finding, because the reviewer could not know it had raised it before, and nothing told it to check
 * that the points reported as fixed really were. An open point is asked for again: the report and the batch
 * gate read only the latest review, so one the next review leaves out would drop from the limitations — and a
 * builder that answers a finding in its outcome, as a batch worker is told to, has written it nowhere else.
 * In a chat only its own review counts: in another chat,
 * "rejected, because …" was never part of the conversation, and a reviewer anchored on an older
 * stranger's findings argues points nobody here raised. In a batch run the model's last review counts, whichever
 * chat ran it: a work order opens a new chat on a model that was reviewed and answered when it was built, its
 * worker is to change one thing, and a reviewer who starts from zero raises every settled point again.
 */
import { capText } from '../format'

/** One entry of the model's review log as GET /provenance/review returns it. */
export interface LoggedReview {
  id?: string
  review?: string
  /** The chat that ran it; absent on reviews logged before the log kept it. */
  chat?: string
  /** Something was edited after the review — this model or another, the backend's counter is shared;
   *  null or absent = not known (an earlier backend session). */
  stale?: boolean | null
  /** The reviewer was stopped at its deadline: findings it had not reached are missing. */
  partial?: boolean
  resolutions?: Array<{ id?: string; finding?: string; resolution?: string; reason?: string }>
}

/** The latest review in the log that this chat ran — with `anyChat`, else the latest of all — or null, also for a
 *  log that is not a list. */
export function previousReviewOf(
  log: unknown,
  chatId: string | undefined,
  anyChat = false
): LoggedReview | null {
  if (!chatId || !Array.isArray(log)) return null
  const written = (log as Array<LoggedReview | null>).filter(
    (r): r is LoggedReview => typeof r?.review === 'string' && !!r.review.trim()
  )
  return written.filter((r) => r.chat === chatId).at(-1) ?? (anyChat ? (written.at(-1) ?? null) : null)
}

/** The dossier section: the earlier findings, their recorded outcomes, and how to treat them. `before`: it
 *  was run in another chat, before the present one took the model up. */
export function previousReviewSection(r: LoggedReview, before = false): string {
  const changed =
    r.stale === true
      ? ' Edits have been made since (to this model or another one).'
      : r.stale === false
        ? ' Nothing has been edited since.'
        : ''
  const cut = r.partial ? ' It was cut off at its deadline, so findings it had not reached are missing.' : ''
  const outcomes = (r.resolutions ?? [])
    .filter((x) => x && typeof x.finding === 'string' && x.finding.trim())
    .map(
      (x) =>
        `- ${x.id ? `${x.id} ` : ''}${x.resolution ?? 'open'}: ${x.finding}${x.reason ? ` — ${x.reason}` : ''}`
    )
  return [
    before
      ? `PREVIOUS REVIEW (of this model, before the present assistant took it up to change it).${cut} The ` +
        'outcomes are those of whoever worked on it then; the model may have changed since. Its findings:'
      : `PREVIOUS REVIEW (run earlier in this chat on this model).${changed}${cut} Its findings:`,
    capText(String(r.review ?? '').trim(), 6_000),
    outcomes.length
      ? `The assistant's recorded outcome per finding:\n${capText(outcomes.join('\n'), 4_000)}`
      : 'No outcome was recorded for any of its findings.',
    'Check each finding recorded as "fixed" against the dossier above and say so if it is not fixed. ' +
      'Raise a "rejected" finding again only with evidence its reason does not answer, and quote that evidence. ' +
      'Raise each finding recorded as "open" again, briefly, unless the dossier above now settles it: only ' +
      "your review's findings reach the report, so an open point you leave out drops from its limitations."
  ].join('\n')
}
