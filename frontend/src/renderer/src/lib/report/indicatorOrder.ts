/**
 * A report's indicator list: what a pick adds and removes, and which indicator leads.
 *
 * The lead is the first indicator. Everything the document reads "against the lead" — the summary
 * figure, the contribution analysis and the elementary flows, the order of every results table — takes
 * index 0, so choosing a lead is a reorder and nothing else.
 */
import { methodKey } from '../../components/IndicatorPicker'

/** `keys` with `lead` moved to the front; the others keep their current order. An unknown key, or the
 *  lead it already is, leaves the list as it was. */
export function withLead(keys: string[], lead: string): string[] {
  if (!keys.includes(lead) || keys[0] === lead) return keys
  return [lead, ...keys.filter((k) => k !== lead)]
}

/** The stored methods with the one under `lead` first — reordered as stored, never rebuilt from the
 *  catalogue, so an indicator this workspace does not know is kept. A key that is no longer there by the
 *  time the write runs changes nothing. */
export function storedWithLead(stored: string[][], lead: string): string[][] {
  const order = withLead(stored.map(methodKey), lead)
  const byKey = new Map(stored.map((m) => [methodKey(m), m]))
  return order.map((key) => byKey.get(key)).filter((m): m is string[] => Boolean(m))
}

/** The stored methods after a pick: `removed` taken out, `added` appended from the catalogue. What is
 *  kept stays as stored — a method missing from the catalogue is not dropped by someone ticking another. */
export function storedAfterPick(
  stored: string[][],
  added: string[],
  removed: string[],
  catalogue: { method: string[] }[]
): string[][] {
  const kept = stored.filter((m) => !removed.includes(methodKey(m)))
  const have = new Set(kept.map(methodKey))
  const fresh = added
    .filter((key) => !have.has(key))
    .map((key) => catalogue.find((m) => methodKey(m.method) === key)?.method)
    .filter((m): m is string[] => Boolean(m))
  return [...kept, ...fresh]
}

/** What the lead decides, for the hover help — said as what a reader of the document will see. */
export const FULL_LEAD_TIP =
  'Listed first in the results, and the one the summary, the contribution analysis and the elementary ' +
  'flows focus on; with variants, the summary figure compares them on it. The AI writer is told which one ' +
  'it is. Choosing another moves it to the front, and the others keep their current order.'
export const SHORT_LEAD_TIP =
  'Listed first in the results, and the one the contribution analysis, the system model’s shares and the ' +
  'elementary flows are read against. Choosing another moves it to the front, and the others keep their ' +
  'current order.'
