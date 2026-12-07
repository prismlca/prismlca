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
  const { accepted, waiting, change } = (e.details ?? {}) as {
    accepted?: number
    waiting?: number
    change?: string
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
    message: `${what} A new run rebuilds them.`,
    confirmLabel: 'Change and outdate',
    danger: true,
    onConfirm: go,
    onCancel: keep
  }
}
