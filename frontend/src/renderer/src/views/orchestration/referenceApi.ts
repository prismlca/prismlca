/**
 * A portfolio's reference values as the page reads and sets them (backend orchestration/reference_routes.py): each
 * family's literature range and its newest research, the anchors with why one rests, the hint for a family off its
 * anchors as a whole, the anchor tolerance, and making a model its family's anchor after a preview of what that would
 * do. The research itself runs in the main process (window.prism.orchestration.research): it spends money.
 */
import { api } from '../../lib/api'

const BASE = '/api/v1/orchestration'
const pf = (id: string): string => `${BASE}/portfolios/${encodeURIComponent(id)}`
const model = (id: string): string => `${BASE}/models/${encodeURIComponent(id)}`

export interface LiteratureRange {
  basis: string
  /** Null: open below, when only studies with a wider boundary (upper bounds) give it. */
  low: number | null
  /** Null: open above, when only studies with a narrower boundary (lower bounds) give it. */
  high: number | null
  n: number
  unit: string
  /** A study with another boundary went into it as a bound. */
  approx?: boolean
}

export interface LiteratureStudy {
  citation: string
  address: string
  year: number | null
  indicator?: string
  value: number | null
  value_high: number | null
  unit: string
  functional_unit: string
  boundary: string
  /** The share of the published value inside the profile's boundary, and how the agent read it off. */
  boundary_share?: number | null
  boundary_how?: string
  /** What the program made of it per basis, with the agent's working. */
  per_basis?: { basis: string; low: number; high: number; how: string }[]
  counted: boolean
  verdict: string
  source_class: string
  confidence: string
}

/** One version of a family's literature research. */
export interface Research {
  id: string
  family: string
  version: number
  outcome: 'running' | 'found' | 'none' | 'failed'
  ranges: LiteratureRange[]
  studies: LiteratureStudy[]
  paragraph: string | null
  queries: string[]
  note: string | null
  model: string | null
  cost_usd: number
  created_at: string
  created_by: string
}

export interface Anchor {
  binding_id: string
  product_id: string
  family: string
  tolerance: number | null
  model: string | null
  name: string | null
  set_at: string
  active: boolean
  rests: string | null
}

export interface FamilyHint {
  basis: string
  factor: number | null
  detail: string
}

export interface References {
  families: Record<string, { current: Research | null; fits: boolean; latest: Research | null }>
  anchors: Anchor[]
  hints: Record<string, FamilyHint>
  anchor_tolerance: number
}

/** What making a model its family's anchor would do (backend reference_check.py ``preview``). */
export interface AnchorPreview {
  possible: boolean
  detail?: string
  family?: string
  basis?: string
  value?: number
  /** The lead indicator's unit, as the value and the median are in. */
  unit?: string
  median?: number | null
  factor_to_median?: number | null
  members?: number
  off?: number
  tolerance?: number
  accepted?: boolean
}

export const referenceApi = {
  overview: (portfolioId: string) => api<References>('GET', `${pf(portfolioId)}/references`),
  setAnchorTolerance: (portfolioId: string, factor: number) =>
    api<Record<string, unknown>>('PUT', `${pf(portfolioId)}/anchor-tolerance`, { anchor_tolerance: factor }),
  anchorPreview: (bindingId: string, tolerance?: number) =>
    api<AnchorPreview>(
      'GET',
      `${model(bindingId)}/anchor-preview${tolerance ? `?tolerance=${encodeURIComponent(String(tolerance))}` : ''}`
    ),
  /** ``accept``: a model still waiting for review is accepted first, with the usual check. */
  setAnchor: (bindingId: string, tolerance: number | null, accept: boolean) =>
    api<{ anchor: Anchor | null; accepted?: { accepted: boolean; why?: string } }>(
      'PUT',
      `${model(bindingId)}/anchor`,
      { tolerance, accept }
    ),
  clearAnchor: (bindingId: string) => api<Record<string, unknown>>('DELETE', `${model(bindingId)}/anchor`)
}

/** "3.1 – 5.2 kg CO2-Eq per l, 4 studies"; "at most 0.22 kg CO2-Eq per l, 2 studies, boundary approximated" */
export function rangeText(r: LiteratureRange, num: (n: number) => string): string {
  const ends =
    r.low === null
      ? `at most ${num(r.high ?? 0)}`
      : r.high === null
        ? `at least ${num(r.low)}`
        : `${num(r.low)} – ${num(r.high)}`
  return (
    `${ends} ${r.unit} per ${r.basis}, ${r.n} ${r.n === 1 ? 'study' : 'studies'}` +
    (r.approx ? ', boundary approximated' : '')
  )
}
