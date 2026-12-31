/**
 * Delivered values that look wrong: how a worker reports one, and what the next worker on the product is told about
 * those on record. The product data are never changed for it — they are the customer's, and are corrected at their
 * source (backend product_doubts.py).
 *
 * Text a model reads, so English, and tested on a model before it changed.
 */
import { CoreError } from './coreCalls'
import { attempts, type ProductDoubt } from './runRecords'
import type { ToolDeps } from './tool'

const text = (v: unknown): string => (typeof v === 'string' ? v.replace(/\s+/g, ' ').trim() : '')

/** The `doubt_data` action. */
export async function doubtData(
  args: Record<string, unknown>,
  deps: Pick<ToolDeps, 'api' | 'attemptId'>
): Promise<string> {
  const [field, likely, reason] = [text(args.field), text(args.likely), text(args.reason)]
  if (!field || !likely || !reason)
    return 'doubt_data needs field (as <product> names it), likely (the right value as you take it) and reason (what shows it).'
  try {
    const d = await attempts.doubt(deps.api, deps.attemptId, {
      field,
      likely: likely.slice(0, 200),
      reason: reason.slice(0, 1000)
    })
    if (d.state !== 'suspected') return `A person has judged this value already. ${judged(d)}`
    return (
      `Recorded: ${d.field}, delivered as ${d.delivered}, is in doubt. The data stay as delivered until the list ` +
      'is corrected. Model with the value the other data support and record it with assume, or ask with need_decision.'
    )
  } catch (e) {
    // A field the product does not have: the backend's sentence names those it has.
    if (e instanceof CoreError && e.code === 'doubt_invalid') return e.message
    throw e
  }
}

const judged = (d: Pick<ProductDoubt, 'state' | 'delivered' | 'right_value'>): string =>
  d.state === 'right'
    ? `It is right as delivered (${d.delivered}): use it.`
    : `It is wrong${d.right_value ? `; the right value is ${d.right_value}: use that` : ': do not use it'}. Do not report it again.`

/** The lines of the `<product>` block about values in doubt; none without any. */
export function doubtLines(doubts: ProductDoubt[] | undefined): string[] {
  if (!doubts?.length) return []
  return [
    'Checked or doubted: what was said about values above. The data stay as delivered until the list is corrected.',
    ...doubts.map((d) => {
      const at = `- ${text(d.field)}, delivered as ${JSON.stringify(text(d.delivered))}: `
      return d.state === 'suspected'
        ? `${at}an earlier attempt takes it for wrong, likely ${JSON.stringify(text(d.likely))}. No person has judged it yet.`
        : `${at}a person judged it. ${judged({ ...d, right_value: d.right_value && JSON.stringify(text(d.right_value)) })}`
    })
  ]
}
