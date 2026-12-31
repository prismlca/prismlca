/** How the Assortment tab writes its figures and names what is left out of a sum. */
import type { Ratio } from './assortmentApi'
import { resultText } from './reviewApi'

/** A total in three significant digits; thousands of kg read as tonnes. */
export function footprintText(value: number | null, unit: string | null): string {
  if (value === null) return '—'
  const tonnes = unit?.startsWith('kg ') && Math.abs(value) >= 1000
  const v = Number((tonnes ? value / 1000 : value).toPrecision(3))
  const text =
    v !== 0 && Math.abs(v) < 0.001 ? resultText(v) : v.toLocaleString('en', { maximumFractionDigits: 6 })
  return `${text} ${tonnes ? `t ${unit!.slice(3)}` : (unit ?? '')}`.trim()
}

export function percentText(part: number | null): string {
  if (part === null) return '—'
  const p = part * 100
  if (p !== 0 && Math.abs(p) < 0.1) return p > 0 ? '< 0.1 %' : '> −0.1 %'
  return `${p.toLocaleString('en', { maximumFractionDigits: 1 })} %`
}

export const ratioText = (ratios: Ratio[], unit: string | null): string =>
  ratios.length ? ratios.map((r) => `${resultText(r.value)} ${unit ?? ''} per ${r.unit}`).join('; ') : '—'

export const ratioTitle = (ratios: Ratio[]): string =>
  ratios.map((r) => `per ${r.unit}: over ${r.products.toLocaleString('en')} products`).join('; ')

const LEFT_OUT: Record<string, string> = {
  no_result: 'without a result',
  no_sales: 'without units sold',
  old_sales: 'with units sold from an earlier delivery only',
  sales_unit: 'sold in a unit that cannot be read as pieces',
  boundary: 'with a result for another system boundary',
  size_changed: 'whose pack size changed since the model was built',
  not_convertible: 'whose result cannot be put per piece sold',
  doubtful: 'whose delivered quantity is confirmed wrong',
  other_unit: 'with a result in another unit'
}

/** "Left out: 12 without a result, 3 without units sold"; empty when every product counts. */
export function leftOutText(reasons: Record<string, number>): string {
  const parts = Object.entries(reasons)
    .sort((a, b) => b[1] - a[1])
    .map(([code, n]) => `${n.toLocaleString('en')} ${LEFT_OUT[code] ?? code}`)
  return parts.length ? `Left out: ${parts.join(', ')}.` : ''
}
