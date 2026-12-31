/** The rows of the chart of the spread per family: which basis can be drawn, and each family's points, median and
 *  literature range on it. */
import type { ResultPoint, ResultsChartData } from './reviewApi'

export interface SpreadRow {
  family: string | null
  points: { value: number; point: ResultPoint }[]
  median: number
  range: { low: number | null; high: number | null; studies: number } | null
}

/** One piece as built; the other bases are the units results are given per ("kg", "l", "Wl"). */
export const PIECE = ''

/** Units that case tells apart, as in the backend (normalize.py `CASED_UNITS`): a count in M (months) is no metre. */
const CASED = new Set(['M'])
const key = (basis: string): string => (CASED.has(basis.trim()) ? basis.trim() : basis.trim().toLowerCase())
const same = (a: string, b: string): boolean => key(a) === key(b)

/** The bases with at least one result, the most frequent first; per piece leads. */
export function basesOf(points: ResultPoint[]): string[] {
  const count = new Map<string, number>()
  for (const p of points) {
    const basis = p.per_quantity?.basis
    if (!basis) continue
    const known = [...count.keys()].find((k) => same(k, basis)) ?? basis
    count.set(known, (count.get(known) ?? 0) + 1)
  }
  return [PIECE, ...[...count.entries()].sort((a, b) => b[1] - a[1]).map(([k]) => k)]
}

function medianOf(values: number[]): number {
  const v = [...values].sort((a, b) => a - b)
  const mid = Math.floor(v.length / 2)
  return v.length % 2 ? v[mid] : (v[mid - 1] + v[mid]) / 2
}

/** One row per family with a result on that basis, by name, products without a family last: no ranking. */
export function spreadRows(d: ResultsChartData, basis: string): SpreadRow[] {
  const by = new Map<string | null, SpreadRow['points']>()
  for (const point of d.points) {
    const per = point.per_quantity
    const value = basis === PIECE ? point.score : per && same(per.basis, basis) ? per.value : null
    if (value !== null) by.set(point.family, [...(by.get(point.family) ?? []), { value, point }])
  }
  return [...by.entries()]
    .sort(([a], [b]) => (a === null ? 1 : b === null ? -1 : a.localeCompare(b)))
    .map(([family, points]) => ({
      family,
      points,
      median: medianOf(points.map((p) => p.value)),
      range: (basis && d.ranges.find((r) => r.family === family && same(r.basis, basis))) || null
    }))
}

/** A logarithmic axis where the values are too far apart to be read on a linear one, and all above zero — a literature
 *  range that ends at or below zero has no place on it. */
export function needsLog(rows: SpreadRow[]): boolean {
  const all = rows.flatMap((r) => r.points.map((p) => p.value))
  const low = Math.min(...all)
  const drawable = rows.every((r) => r.range?.high == null || r.range.high > 0)
  return drawable && all.length > 0 && low > 0 && Math.max(...all) / low > 30
}
