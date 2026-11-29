/** What "Check & store" says when the backend refuses a held draft because the report moved under it.
 *
 * A draft carries the snapshot and the chapter wording it was written against (`Draft` in draftCache).
 * The backend refuses it when either has moved — its error names the mechanism, not what the author can
 * do about a text that is still held. These sentences do: what happened, that nothing was stored, that
 * the draft is kept, and the two ways on.
 */
export function draftRefusal(code: string | undefined, chapter: string): string | null {
  if (code === 'report_text_moved')
    return (
      `This draft was written against an earlier wording of “${chapter}”. The chapter has changed since, ` +
      'and storing the draft would overwrite the newer text — so nothing was stored. The draft is kept: ' +
      'discard it to keep the chapter as it is, or write the chapter again.'
    )
  if (code === 'report_snapshot_moved')
    return (
      `This draft of “${chapter}” was written against earlier numbers — the model was recalculated or a ` +
      'study setting changed since — and its figures could point at other results now, so nothing was ' +
      'stored. The draft is kept for you to read: write the chapter again to get one for today’s numbers.'
    )
  return null
}
