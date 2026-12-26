/**
 * What a pilot's reviewer said against a knowledge entry the pilot wrote: the setting it breaks, the words that do
 * it, and what became of it — corrected since, or left with the pilot's reason (backend entry_objections.py). Shown
 * at the pilots' release and in the entry; it holds nothing back.
 */
import type { EntryObjection as Objection } from '../../../../shared/orchestration'

export default function EntryObjection({
  id,
  objection: o
}: {
  id: string
  objection: Objection
}): JSX.Element {
  return (
    <p className={`orch-reference-line${o.open ? ' off' : ''}`} aria-label={`Reviewer’s objection to ${id}`}>
      The reviewer of {o.product ?? 'the pilot'} says v{o.version} breaks “{o.setting}”: “{o.words}”.{' '}
      {!o.open
        ? 'Changed since.'
        : o.reason
          ? `The pilot left it: ${o.reason}`
          : 'The pilot left it and gave no reason.'}
    </p>
  )
}
