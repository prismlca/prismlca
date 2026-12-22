/**
 * What a family's research found, judged by the program rather than by the agent that found it: which studies count,
 * at which address, what each comes to per basis, and the literature range per basis from them.
 *
 * A study counts only when the agent calls it comparable, its address is one the provider's search delivered (the
 * page itself, or a delivered page whose address holds its DOI), its figures are numbers that can be converted, and
 * no other study already counted is the same one (same DOI, same page, or same first author and year). Its value per
 * basis is the program's own arithmetic: value × boundary share × the factor the agent wrote out. Whether those
 * operands are right, only a person can say: each study keeps the agent's working beside the result.
 *
 * A study whose boundary is wider than the profile's (to the shop) counts as an upper bound, a narrower one (at the
 * farm gate) as a lower bound. A side of the range is closed by a matching study or a bound from that side, and then
 * spans every figure; a side nothing closes stays open, and no reduction for the stages that differ is guessed.
 *
 * From three counted studies on, one that lies more than ten times from the median of the others no longer counts: a
 * single study that assumed something the others did not would otherwise set an end of the range alone. It stays in
 * the list with that reason, so a person can still open it and decide otherwise.
 */
import { unitKey } from '../../shared/orchestration'
import { isProviderLink, urlKey } from '../ai/citationBook'

/** What the agent's citations give the judge: whether a written address is a delivered page, the page a provider's
 *  link stands for, and that page's address as delivered. */
export interface Delivered {
  has(url: string): boolean
  page(url: string): string | null
  delivered(url: string): string | null
}

/** What a study's figure is to the profile's boundary: the value inside it, or a bound from one side. */
export type Bound = '' | 'upper' | 'lower'

export interface StudyBasis {
  basis: string
  low: number
  high: number
  how: string
  bound: Bound
}

export interface JudgedStudy {
  /** Its place in the research's own list, which its paragraph cites ([1], [2]) whichever studies count; a
   *  research stored without it numbers its studies in the order they are listed. */
  number?: number
  citation: string
  url: string
  doi: string
  year: number | null
  indicator: string
  boundary: string
  functional_unit: string
  value: number | null
  value_high: number | null
  unit: string
  boundary_share: number | null
  boundary_how: string
  boundary_fit: string
  boundary_differs: string
  bound: Bound
  comparable: boolean
  why: string
  source_class: string
  confidence: string
  confidence_note: string
  /** The address a person opens: the delivered page, or the DOI's resolver. Empty when there is none. */
  address: string
  per_basis: StudyBasis[]
  counted: boolean
  /** Why it does not count, or what it counts as. */
  verdict: string
}

export interface LiteratureRange {
  basis: string
  /** Null: open below — only upper bounds gave it. */
  low: number | null
  /** Null: open above — only lower bounds gave it. */
  high: number | null
  n: number
  unit: string
  /** A bound went into it: its boundary is approximated. */
  approx: boolean
}

export interface Judged {
  studies: JudgedStudy[]
  ranges: LiteratureRange[]
  paragraph: string
  none: string
}

const MAX_STUDIES = 20
const MAX_PARAGRAPH = 500

const text = (v: unknown, max = 600): string => (typeof v === 'string' ? v.trim().slice(0, max) : '')
const num = (v: unknown): number | null =>
  typeof v === 'number' && Number.isFinite(v)
    ? v
    : typeof v === 'string' && v.trim() && Number.isFinite(Number(v))
      ? Number(v)
      : null
const isObj = (v: unknown): v is Record<string, unknown> => !!v && typeof v === 'object' && !Array.isArray(v)

/** A DOI as it is compared: the bare `10.…/…` part up to a query or fragment, lower case. */
export function bareDoi(raw: string): string {
  const m = /10\.\d{4,9}\/[^\s"<>?#]+/i.exec(raw)
  return m ? m[0].replace(/[.,;)\]]+$/, '').toLowerCase() : ''
}

const decoded = (url: string): string => {
  try {
    return decodeURIComponent(url)
  } catch {
    return url
  }
}

/** The address a study counts under, or why it has none. */
function addressOf(
  url: string,
  doi: string,
  book: Delivered,
  cited: string[]
): { address: string; why?: string } {
  if (url && book.has(url)) {
    // A provider's link counts only as the page it was resolved to; one never resolved leads nowhere.
    const page = book.page(url)
    const address = page ? (book.delivered(page) ?? page) : ''
    if (address && !isProviderLink(address)) return { address }
  }
  // A delivered page holds the DOI whole: as its address's DOI, or with the page's path going on after it.
  const d = bareDoi(doi) || bareDoi(url)
  if (
    d &&
    cited.some((c) => {
      const found = bareDoi(decoded(c))
      return found === d || found.startsWith(`${d}/`)
    })
  )
    return { address: `https://doi.org/${d}` }
  return {
    address: '',
    why: url || doi ? 'its address is not among the pages the search delivered' : 'it gives no address'
  }
}

/** One study as the agent gave it, cleaned and judged; ``seen`` holds the identities already counted. */
function judge(
  raw: Record<string, unknown>,
  number: number,
  bases: string[],
  book: Delivered,
  cited: string[],
  seen: Set<string>
): JudgedStudy {
  const value = num(raw.value)
  const high = num(raw.value_high)
  const share = num(raw.boundary_share)
  const fit = text(raw.boundary_fit, 20).toLowerCase()
  const bound: Bound = fit === 'wider' ? 'upper' : fit === 'narrower' ? 'lower' : ''
  const s: JudgedStudy = {
    number,
    citation: text(raw.citation, 400),
    url: text(raw.url, 600),
    doi: text(raw.doi, 200),
    year: num(raw.year) !== null ? Math.round(num(raw.year) as number) : null,
    indicator: text(raw.indicator, 200),
    boundary: text(raw.boundary, 100),
    functional_unit: text(raw.functional_unit, 200),
    value,
    value_high: high,
    unit: text(raw.unit, 60),
    boundary_share: share,
    boundary_how: text(raw.boundary_how, 400),
    boundary_fit: fit,
    boundary_differs: text(raw.boundary_differs, 300),
    bound,
    comparable: raw.comparable === true,
    why: text(raw.why, 400),
    source_class: text(raw.source_class, 40),
    confidence: text(raw.confidence, 40),
    confidence_note: text(raw.confidence_note, 200),
    address: '',
    per_basis: [],
    counted: false,
    verdict: ''
  }
  const where = addressOf(s.url, s.doi, book, cited)
  s.address = where.address
  const refuse = (why: string): JudgedStudy => ({ ...s, verdict: `Not counted: ${why}.` })
  if (!s.citation) return refuse('it names no study')
  if (!s.comparable) return refuse(`not comparable${s.why ? ` (${s.why})` : ''}`)
  if (where.why) return refuse(where.why)
  if (value === null || value === 0) return refuse('its value is no number other than zero')
  if (high !== null && Math.sign(high) !== Math.sign(value)) return refuse('its range has two signs')
  if (share === null || !(share > 0 && share <= 1)) return refuse('its boundary share is not between 0 and 1')
  if (bound && share !== 1) return refuse('a bound keeps its whole figure, but its boundary share is not 1')
  const steps = Array.isArray(raw.to_basis) ? raw.to_basis.filter(isObj) : []
  for (const basis of bases) {
    const step = steps.find((t) => unitKey(text(t.basis)) === unitKey(basis))
    const factor = step ? num(step.factor) : null
    if (!step || factor === null || !(factor > 0)) continue
    const a = value * share * factor
    const b = (high ?? value) * share * factor
    s.per_basis.push({ basis, low: Math.min(a, b), high: Math.max(a, b), how: text(step.how, 400), bound })
  }
  if (!s.per_basis.length) return refuse('no conversion to a basis the family needs')
  const author = s.citation.split(/[\s,]/)[0]?.toLowerCase() ?? ''
  // First author and year only with a year: two undated studies of one author are not the same one for it.
  const ids = [
    bareDoi(s.doi) && `doi:${bareDoi(s.doi)}`,
    `url:${urlKey(s.address)}`,
    s.year !== null && author && `ay:${author}:${s.year}`
  ]
  const same = ids.find((id) => id && seen.has(id))
  if (same) return refuse('the same study as one listed before it')
  for (const id of ids) if (id) seen.add(id)
  const differs = s.boundary_differs ? `: ${s.boundary_differs}` : ''
  const verdict =
    bound === 'upper'
      ? `Counted as an upper bound (wider boundary${differs}).`
      : bound === 'lower'
        ? `Counted as a lower bound (narrower boundary${differs}).`
        : 'Counted.'
  return { ...s, counted: true, verdict }
}

/** The range at one basis from the counted studies' parts there. A matching part or a lower bound closes the lower
 *  end, a matching part or an upper bound the upper one; a closed end spans every figure, so a study that disagrees
 *  (a lower bound above the others, an upper bound below them) widens the range instead of standing outside it. An
 *  end nothing closes stays open. */
function rangeOf(basis: string, parts: StudyBasis[], n: number, unit: string): LiteratureRange {
  const low = parts.some((p) => p.bound !== 'upper') ? Math.min(...parts.map((p) => p.low)) : null
  const high = parts.some((p) => p.bound !== 'lower') ? Math.max(...parts.map((p) => p.high)) : null
  return { basis, low, high, n, unit, approx: parts.some((p) => p.bound !== '') }
}

/** How many times from the median of the others a study may lie before it no longer counts. */
const OUTLIER_TIMES = 10
/** Studies counted at a basis before one of them can be left out as an outlier there. */
const OUTLIER_FROM = 3

const median = (xs: number[]): number => {
  const s = [...xs].sort((a, b) => a - b)
  const mid = s.length >> 1
  return s.length % 2 ? s[mid] : (s[mid - 1] + s[mid]) / 2
}

const sig = (x: number): string => String(Number(x.toPrecision(3)))

interface Outlier {
  study: JudgedStudy
  basis: string
  /** The study's figure there, as a person reads it: one value or its range. */
  figure: string
  others: number
  times: number
}

/** The study lying farthest from the median of the others at one basis, when that is more than ten times; null with
 *  fewer than three studies there or with figures of both signs, which no ratio compares. A study's own range has to
 *  lie that far as a whole. */
function outlierAt(basis: string, counted: JudgedStudy[]): Outlier | null {
  const at = counted.flatMap((study) =>
    study.per_basis.filter((p) => p.basis === basis).map((part) => ({ study, part }))
  )
  if (at.length < OUTLIER_FROM) return null
  const sign = Math.sign(at[0].part.low)
  if (at.some(({ part }) => Math.sign(part.low) !== sign || Math.sign(part.high) !== sign)) return null
  const size = (p: StudyBasis): [number, number] => {
    const [a, b] = [Math.abs(p.low), Math.abs(p.high)]
    return [Math.min(a, b), Math.max(a, b)]
  }
  let worst: Outlier | null = null
  for (const [i, { study, part }] of at.entries()) {
    const others = median(at.filter((_, j) => j !== i).map(({ part: o }) => (size(o)[0] + size(o)[1]) / 2))
    const [lo, hi] = size(part)
    const times = hi < others ? others / hi : lo > others ? lo / others : 1
    if (times > OUTLIER_TIMES && (!worst || times > worst.times)) {
      const figure = part.low === part.high ? sig(part.low) : `${sig(part.low)}–${sig(part.high)}`
      worst = { study, basis, figure, others: sign * others, times }
    }
  }
  return worst
}

/** The studies with their outliers taken out one at a time, the farthest first, for as long as three or more remain
 *  counted at a basis: the median moves once one is gone, so the next is judged against the ones that stay. */
function withoutOutliers(studies: JudgedStudy[], bases: string[], unit: string): JudgedStudy[] {
  let out = studies
  for (;;) {
    const counted = out.filter((s) => s.counted)
    const found = bases
      .map((b) => outlierAt(b, counted))
      .reduce<Outlier | null>((a, b) => (b && (!a || b.times > a.times) ? b : a), null)
    if (!found) return out
    const verdict =
      `Not counted: an outlier, more than ten times from the median of the other studies ` +
      `(${found.figure} against ${sig(found.others)} ${unit} per ${found.basis}).`
    out = out.map((s) => (s === found.study ? { ...s, counted: false, verdict } : s))
  }
}

/** The agent's answer judged: each study with its verdict, the range per basis from the counted ones, and the
 *  paragraph without addresses. ``bases`` are those the family needs; ``unit`` the indicator's. */
export function judgeAnswer(
  answer: unknown,
  bases: string[],
  unit: string,
  book: Delivered,
  cited: string[]
): Judged {
  if (!isObj(answer) || !Array.isArray(answer.studies))
    throw new Error('The research answered without its list of studies')
  const a = answer
  // Numbered as the agent listed them, before anything is dropped: its paragraph cites them by these numbers.
  const raw = (answer.studies as unknown[])
    .map((r, i) => ({ r, number: i + 1 }))
    .filter((e): e is { r: Record<string, unknown>; number: number } => isObj(e.r))
    .slice(0, MAX_STUDIES)
  const seen = new Set<string>()
  const studies = withoutOutliers(
    raw.map(({ r, number }) => judge(r, number, bases, book, cited, seen)),
    bases,
    unit
  )
  const ranges: LiteratureRange[] = []
  for (const basis of bases) {
    const parts = studies
      .filter((s) => s.counted)
      .flatMap((s) => s.per_basis.filter((p) => p.basis === basis))
    if (parts.length) ranges.push(rangeOf(basis, parts, parts.length, unit))
  }
  const paragraph = text(a.paragraph, 2000)
    .replace(/\bhttps?:\/\/\S+/gi, '')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, MAX_PARAGRAPH)
  return { studies, ranges, paragraph, none: text(a.none, 400) }
}
