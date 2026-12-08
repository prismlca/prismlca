/**
 * The question a profile or rule change asks before it makes models outdated. The backend refuses such a
 * change with how many models were built on the earlier state (409 `revision_outdates_models`); the page
 * asks, and writes it again with `confirm` only when the person goes ahead. The pages write a field as soon
 * as it is left, so a slip would otherwise send every model of the portfolio back to be rebuilt.
 */
import { ApiError } from '../../lib/api'
import type { ConfirmSpec } from '../ConfirmDialog'

/** The question for a refused write, or null when `e` is another failure. `go` writes again with confirm;
 *  `keep` puts the page back to what is stored. Worded from the error's details: its hint speaks to an API
 *  client ("send it again with confirm"), and the dialog's buttons say that here. */
export function outdateQuestion(e: unknown, go: () => void, keep: () => void): ConfirmSpec | null {
  if (!(e instanceof ApiError) || e.code !== 'revision_outdates_models') return null
  const { accepted, waiting, change, without_run } = (e.details ?? {}) as {
    accepted?: number
    waiting?: number
    change?: string
    without_run?: number
  }
  const counts = [
    [accepted, 'accepted'],
    [waiting, 'waiting']
  ]
    .filter((c): c is [number, string] => typeof c[0] === 'number' && c[0] > 0)
    .map(([n, word]) => `${n} ${word} model${n === 1 ? '' : 's'}`)
    .join(' and ')
  const what =
    change && counts
      ? `Changing ${change} makes ${counts} outdated: they were built on the earlier one.`
      : 'This change makes models outdated: they were built on the earlier state.'
  return {
    title: 'Make models outdated?',
    message: `${what} ${after(without_run ?? 0, (accepted ?? 0) + (waiting ?? 0))}`,
    confirmLabel: 'Change and outdate',
    danger: true,
    onConfirm: go,
    onCancel: keep
  }
}

/** What becomes of them: a new run rebuilds them, unless the change is one a model goes back to review from
 *  without a run (returning.py), which the backend counts in `without_run`. */
function after(back: number, all: number): string {
  const queue = '(“Back to review…” in the review queue)'
  if (back <= 0) return 'A new run rebuilds them.'
  if (back >= all) return `They can go back to review without AI ${queue}, or a new run rebuilds them.`
  return `${back} of them can go back to review without AI ${queue}; a new run rebuilds the others.`
}
