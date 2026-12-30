/** What the Versions tab says: names it suggests, states, indicators and differences. */
import { methodName, resultText } from './reviewApi'
import { MODEL_STATE_LABEL } from './runApi'
import type { Calculated, ComparedResult, ComparedRow, StoredReference } from './versionsApi'

/** The name for the next version: one number higher than any "v<number>…" there is, with the year. */
export function nextName(names: string[], year = new Date().getFullYear()): string {
  const used = names.map((n) => Number(/^v(\d+)/i.exec(n.trim())?.[1] ?? 0))
  return `v${Math.max(0, ...used) + 1}_${year}`
}

/** The name a model of a version is suggested to be opened under. A model's name holds no slash; a version's may. */
export const copyName = (model: string, version: string): string =>
  `${model} (${version.replace(/\//g, '-')})`

/** The end of the sentence that deleting a portfolio says about its versions. */
export const savedVersions = (count: number | undefined): string =>
  !count ? '' : count === 1 ? ' and its saved version' : ` and its ${count} saved versions`

export function stateText(state: string): string {
  const said = MODEL_STATE_LABEL[state.replace(/ /g, '_')] ?? state
  return said.charAt(0).toUpperCase() + said.slice(1)
}

/** An indicator's key back as its name; `whole` with every part. */
export function indicatorName(key: string, whole = false): string {
  try {
    const parts = JSON.parse(key) as string[]
    return whole ? parts.join(' › ') : methodName(parts)
  } catch {
    return key
  }
}

export const referenceText = (r: StoredReference | null): string =>
  r?.amount === null || r?.amount === undefined
    ? '—'
    : [r.amount.toLocaleString('en'), r.unit, r.name].filter(Boolean).join(' ')

/** "+0.12 (+8 %)", or null where there is no difference to state. */
export function differenceText(r: ComparedResult): string | null {
  if (r.difference === null) return null
  if (r.difference === 0) return 'the same'
  const sign = r.difference > 0 ? '+' : '−'
  const share =
    r.relative === null
      ? ''
      : ` (${sign}${Math.abs(r.relative * 100).toLocaleString('en', { maximumFractionDigits: 1 })} %)`
  return `${sign}${resultText(Math.abs(r.difference))}${share}`
}

const MODEL_TEXT: Record<NonNullable<ComparedRow['model']>, string> = {
  added: 'Model built since',
  removed: 'Model gone since',
  changed: 'Model changed',
  same: '',
  unknown: 'Not on record whether the model changed'
}

const CALCULATED_TEXT: Record<Calculated, string> = {
  current: 'Results are up to date again',
  earlier: 'Changed after its last calculation',
  unknown: 'Not on record whether the results are up to date'
}

/** What happened to a product between the two states, apart from its fields and results. */
export function changesOf(r: ComparedRow): string[] {
  const out: string[] = []
  if (r.status === 'new') out.push('New product')
  if (r.status === 'gone') out.push('No longer in the product list')
  if (r.model && MODEL_TEXT[r.model]) out.push(MODEL_TEXT[r.model])
  const [before, after] = r.states
  if (before && after && before !== after) out.push(`${stateText(before)} → ${stateText(after)}`)
  const [was, is] = r.calculated
  if (was && is && was !== is) out.push(CALCULATED_TEXT[is])
  if (r.background) out.push(`Another background: ${r.background}`)
  return out
}
