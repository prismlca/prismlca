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

/** A catalogue entry as far as the default lead needs it: the path, and whether it carries the ★. */
type Catalogued = { method: string[]; recommended?: boolean }

/**
 * The indicator a report leads with until someone picks one: a ★ (recommended) indicator with "climate"
 * in its name — climate change is the comparison most readers come for — and otherwise the first by name.
 * Among several of either, the first by name; the family does not take part, so "acidification" comes
 * before "climate change" whichever families they are from. Undefined for an empty list.
 */
export function defaultLead(keys: string[], catalogue: Catalogued[]): string | undefined {
  const byKey = new Map(catalogue.map((m) => [methodKey(m.method), m]))
  const name = (key: string): string =>
    (byKey.get(key)?.method ?? key.split(' / ')).slice(1).join(' / ').toLowerCase()
  const climate = keys.filter((k) => byKey.get(k)?.recommended && name(k).includes('climate'))
  const pool = climate.length ? climate : keys
  return [...pool].sort((a, b) => name(a).localeCompare(name(b)) || a.localeCompare(b))[0]
}

/** `stored` with the default lead first — a new report's list, before anyone could choose. */
export const storedWithDefaultLead = (stored: string[][], catalogue: Catalogued[]): string[][] =>
  storedWithLead(stored, defaultLead(stored.map(methodKey), catalogue) ?? '')

/**
 * A full report's patch for a pick: the methods after it, led by the lead the author chose while it is
 * still picked, and by the default otherwise. Removing the chosen lead hands the choice back. A report
 * stored before `lead_chosen` existed has no such field; its lead may have been picked by hand, so it
 * counts as chosen while it has indicators — new reports are created with `lead_chosen: false`.
 */
export function pickPatch(
  r: { methods?: string[][]; lead_chosen?: boolean } | null | undefined,
  added: string[],
  removed: string[],
  catalogue: Catalogued[]
): { methods: string[][]; lead_chosen?: boolean } {
  const methods = storedAfterPick(r?.methods ?? [], added, removed, catalogue)
  const lead = r?.methods?.[0]
  const chosen = r?.lead_chosen ?? Boolean(lead)
  if (chosen && lead && !removed.includes(methodKey(lead))) return { methods }
  return { methods: storedWithDefaultLead(methods, catalogue), lead_chosen: false }
}

/** A full report's patch for a lead picked by hand. */
export const leadPatch = (
  r: { methods?: string[][] } | null | undefined,
  key: string
): { methods: string[][]; lead_chosen: boolean } => ({
  methods: storedWithLead(r?.methods ?? [], key),
  lead_chosen: true
})

/** The short report's keys after a pick, by the same rule as `pickPatch`: the chosen lead stays first
 *  while it is picked; otherwise the default leads and the choice is handed back. */
export function keysAfterPick(
  previous: string[],
  next: string[],
  chosen: boolean,
  catalogue: Catalogued[]
): { keys: string[]; chosen: boolean } {
  const lead = previous[0]
  if (chosen && lead && next.includes(lead)) return { keys: withLead(next, lead), chosen: true }
  return { keys: withLead(next, defaultLead(next, catalogue) ?? ''), chosen: false }
}

/** What the lead decides, for the hover help — said as what a reader of the document will see. */
export const FULL_LEAD_TIP =
  'Listed first in the results, and the one the summary, the contribution analysis and the elementary ' +
  'flows focus on; with variants, the summary figure compares them on it. The AI writer is told which one ' +
  'it is. Choosing another moves it to the front, and the others keep their current order. Until you ' +
  'choose, a ★ indicator with climate in its name leads when you picked one, otherwise the first by name.'
export const SHORT_LEAD_TIP =
  'Listed first in the results, and the one the contribution analysis, the system model’s shares and the ' +
  'elementary flows are read against. Choosing another moves it to the front, and the others keep their ' +
  'current order. Until you choose, a ★ indicator with climate in its name leads when you picked one, ' +
  'otherwise the first by name.'
