/**
 * How far an assumed value moves the lead result across its plausible range: the model calculated with the parameter
 * at each bound, against the result it has. Measured, not scaled from a slope — a value that divides, or stands for a
 * remainder, moves the result by more than its share.
 *
 * Only a parameter can be set to a value. What cannot be measured stays null and is counted by its share: no range, a
 * value that is not the one the parameter has (the assumption is about something else, or the model moved on), a bound
 * the parameter's rule refuses or that breaks another's, a calculation that failed.
 */
import { paramRanges, type Transport } from './coreCalls'
import type { Assumption } from './runRecords'
import { scaleOf } from './unitScale'

/** How closely the stated value has to meet the parameter's: a rounded figure still does. */
const SAME = 0.005

/** The model's result, and what each parameter asked about gives; one that could not be calculated has no scores. */
interface Ranges {
  score: number
  ranges: Array<{ param: string; scores?: number[]; breaks?: unknown[] }>
}

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)

export interface Held {
  value: number
  unit?: string | null
}

const named = (u: unknown): boolean => typeof u === 'string' && u.trim() !== ''

/** What turns the assumption's figures into the parameter's ("0.25 g" where it holds kilograms, "10 %" where it holds
 *  a share): what their units say, never what would make the figures fit. Null when the units measure different things
 *  or the values disagree. Where one side names no unit, the figures have to agree as they are. */
export function factorTo(value: number, stated: unknown, held: Held): number | null {
  const [from, to] = [scaleOf(stated), scaleOf(held.unit)]
  const alike = from.kind === to.kind
  if (!alike && named(stated) && named(held.unit)) return null
  const f = alike ? from.size / to.size : 1
  return Math.abs(value * f - held.value) <= SAME * Math.abs(held.value) ? f : null
}

/** The larger relative change of the result over the range; null when the answer does not carry one. */
export function moveOf(score: unknown, range: Ranges['ranges'][number] | undefined): number | null {
  if (!range?.scores || range.breaks?.length || range.scores.length !== 2) return null
  const base = num(score)
  if (base === null || Math.abs(base) < 1e-12) return null
  const moved = range.scores.map((s) => (num(s) === null ? NaN : Math.abs((s - base) / base)))
  return moved.some(Number.isNaN) ? null : Math.max(...moved)
}

/** Each standing assumption's move, by id; one that cannot be measured is left out. `held`: the model's parameters
 *  with the values and units they have. */
export async function movesOf(
  api: Transport,
  database: string,
  code: string,
  lead: string[],
  standing: Assumption[],
  held: ReadonlyMap<string, Held>
): Promise<Map<string, number>> {
  const asked: Array<{ id: string; param: string; values: number[] }> = []
  for (const a of standing) {
    if (a.target.kind !== 'parameter' || a.target.database !== database) continue
    const now = held.get(a.target.name)
    const [value, low, high] = [num(a.body?.value), num(a.body?.low), num(a.body?.high)]
    if (now === undefined || value === null || low === null || high === null) continue
    const f = factorTo(value, a.body?.unit, now)
    if (f === null) continue
    asked.push({ id: a.id, param: a.target.name, values: [low * f, high * f] })
  }
  const out = new Map<string, number>()
  if (!asked.length) return out
  const ranges = asked.map(({ param, values }) => ({ param, values }))
  const run = await paramRanges<Ranges>(api, database, code, lead, ranges).catch(() => null)
  asked.forEach(({ id }, i) => {
    const move = moveOf(run?.score, run?.ranges[i])
    if (move !== null) out.set(id, move)
  })
  return out
}
