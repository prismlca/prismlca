/**
 * The review of a portfolio as the page reads it (backend orchestration/review_routes.py): the review queue
 * with each product's priority and why, accepting models, where one model stands (for the canvas), answering
 * decisions that several products wait for, the products' supplier values and the family anchors, and the results
 * with their export. Like every orchestration change, accepting and
 * answering are refused while a batch run holds the workspace: a person pauses the run first.
 */
import { api } from '../../lib/api'
import type { PilotMark } from './api'
import type { Judgement, ListedDoubt, ProductDoubt } from './doubtsApi'

const BASE = '/api/v1/orchestration'
const pf = (id: string): string => `${BASE}/portfolios/${encodeURIComponent(id)}`
/** The most models one accept request may name (the backend's accepting.MAX_AT_ONCE). */
/** Models per accept request: small enough that the page can say how far a long acceptance has come. */
export const ACCEPT_AT_ONCE = 100
/** Items of one queue group on a page (backend review.py `GROUP_PAGE`). */
export const GROUP_PAGE = 50
/** The most products one scores request may name (backend review_routes.py `product_scores`). */
const SCORES_AT_ONCE = 500

export type Light = 'red' | 'yellow' | 'green'

/** One part of the review priority: which signal, its points and what it saw. */
export interface Reason {
  signal: string
  points: number
  detail: string
  /** What the reason counts, one by one: the open findings, the assumptions with their share. */
  items?: { label: string; text: string }[]
}

export interface Thresholds {
  red: number
  yellow: number
}

/** A product's supplier value (backend references.py): what the customer says the product's result is. It goes
 *  into the scoring only, never to the worker or the reviewer. */
export interface SupplierValue {
  value: number
  unit: string
  /** piece, kg, l, m², m, or a counted unit an import gave. */
  per: string
  method: string[]
  /** A factor above 1: within value/tolerance … value·tolerance. */
  tolerance: number
  source: string
  boundary: string
  origin: 'import' | 'person'
  set_at: string
  set_by: string
}

/** How a model stands against one kind of reference (backend reference_check.py). */
export interface ReferenceCheck {
  kind: 'supplier' | 'anchor' | 'literature'
  state: 'within' | 'off' | 'no_result' | 'not_built' | 'not_comparable' | 'other_boundary' | 'is_anchor'
  detail: string
  factor?: number
  points?: number
  /** Literature: whether the range counts (two comparable studies or more). */
  counts?: boolean
}

export type ReferenceChecks = Partial<Record<ReferenceCheck['kind'], ReferenceCheck>>

/** What changed since a run built a model that went back to review without one (backend returning.py). */
export interface AfterBuild {
  at: string
  run_id: string
  task_id: string
  changes: string[]
}

/** How many outdated models would go back to review without a run, and why the others would not. */
export interface BackPreview {
  back: number
  stay: number
  why: Array<{ reason: string; models: number }>
}

/** What a worker says about its model beside its own score. The priority does not weigh any of it. */
export interface WorkerWords {
  /** Up to four sentences for the person who decides; null for a model from before workers named concerns. */
  concerns?: string[] | null
  /** For a model that started as a copy: what became of the concerns about the copied model. */
  copied_concerns?: Array<{
    concern: string
    result: 'holds' | 'settled' | 'unanswered'
    reason: string
  }> | null
  open_points?: string[] | null
  /** Older models only: one sentence on the score. */
  self_reason?: string | null
}

/** A product as the queue shows it. */
export interface ReviewItem extends WorkerWords {
  product_id: string
  key: string
  name: string | null
  family: string | null
  binding_id: string | null
  model: string | null
  state: string | null
  /** published: a model waits for review or was accepted; attention: the checks gave up; deferred: the
   *  worker said it cannot be modelled responsibly yet. */
  kind: 'published' | 'attention' | 'deferred' | null
  priority: number | null
  light: Light | null
  reasons: Reason[] | null
  self_score: number | null
  summary: string | null
  stale_reason: string | null
  /** Its name or category changed since its family was set. */
  family_behind?: boolean
  /** Its model was built as its family's pilot. */
  pilot?: PilotMark | null
  chat_id: string | null
  note: string | null
  lead_result: { score: number | null; unit: string } | null
  /** Per kg, l, m² or m of product, or per counted unit (Wl, St) where the data declare only a count. */
  per_quantity: { value: number; basis: string } | null
  /** Why there is none, when the delivered quantity is confirmed wrong. */
  quantity_doubt?: string | null
  /** What was said of the delivered values the model was built from. */
  doubts?: ProductDoubt[]
  supplier?: SupplierValue | null
  reference_check?: ReferenceChecks | null
  accepted_at: string | null
  /** In the red group: the worker trusted it, the signals do not. */
  confident_but_odd?: boolean
  /** In the sample: drawn at random, its family's best seller, or a green one the worker doubted. */
  sampled?: 'drawn' | 'best_seller' | 'doubted' | null
  /** Given back to review without a run: what changed since a run built it. */
  after_build?: AfterBuild | null
  /** An outdated model: what only a new run answers, so it cannot go back to review without one; empty when
   *  nothing does. */
  needs_run?: string[]
  /** An outdated model a run that has not ended still holds: it can go back once that run ends. */
  held_by_run?: boolean
}

export interface DecisionGroup {
  group_id: string
  question: string
  family: string | null
  affects: string[]
  consequences: string[]
  options: string[]
  info_needed: string[]
  /** Every waiting product by name; `product_count` counts them. */
  products: Array<{ id: string; key: string; name: string | null }>
  product_count: number
  needs: string[]
  runs: number
  /** Delivered values of the waiting products a worker takes for wrong, not judged yet. */
  doubts?: ListedDoubt[]
  /** Set when the workers reported their products in the wrong family (backend family_report.py): answered by
   *  moving or keeping them, never by a text. `to` is the family they named; null when none fits. */
  report?: { from: string; to: string | null; reasons: Array<{ product_id: string; reason: string }> }
}

export type QueueGroup = 'back' | 'red' | 'odd' | 'references' | 'sample' | 'yellow' | 'deferred' | 'stale'

export interface ReviewQueue {
  thresholds: Thresholds
  lead: string[] | null
  groups: Record<QueueGroup, ReviewItem[]>
  decisions: DecisionGroup[]
  /** Runs whose pilots wait for their release on the run board. */
  pilots: Array<{ run_id: string; title: string; updated_at: string }>
  /** The green models waiting for review: what "Accept all green" accepts (never one back without a run). */
  green_waiting: string[]
  /** `doubts`: delivered values in doubt nobody has judged yet. */
  counts: Record<QueueGroup | 'decisions' | 'pilots' | 'waiting' | 'green', number> & { doubts?: number }
}

export interface ProductScore extends WorkerWords {
  /** Given back to review without a run: what changed since a run built it. */
  after_build?: AfterBuild | null
  priority: number | null
  light: Light | null
  self_score: number | null
  reasons: Reason[]
  binding_id: string | null
  state: string | null
  supplier: SupplierValue | null
  reference_check: ReferenceChecks | null
}

export interface Scores {
  scores: Record<string, ProductScore>
  thresholds?: Thresholds
  /** The indicators a supplier value can be given for: the profile's, or the lead one. */
  methods: string[][]
}

export interface AcceptOutcome {
  binding_id: string
  accepted: boolean
  why?: string
  stale?: boolean
  model?: string
}

export interface ResultValue {
  score: number | null
  unit: string | null
  origin: 'accepted' | 'published'
}

export interface ResultRow {
  product_id: string
  key: string
  name: string | null
  family: string | null
  /** Its model was built as its family's pilot. */
  pilot?: PilotMark | null
  model: string | null
  state: string
  light: Light | null
  priority: number | null
  self_score: number | null
  reference: string | null
  chat_id: string | null
  values: Record<string, ResultValue>
  /** The customer's value for the product, shown beside the built one; never given to a worker or reviewer. */
  supplier?: SupplierValue | null
  reference_check?: ReferenceChecks | null
  /** Why the product has no result at all. */
  empty: string | null
}

export interface Spread {
  n: number
  min: number
  median: number
  max: number
}

export interface FamilySpread {
  family: string | null
  products: number
  with_result: number
  unit: string | null
  per_piece: Spread | null
  per_kg: Spread | null
  per_l: Spread | null
  /** Per m², m or counted unit (Wl, St), one spread per unit, the most used first. */
  per_count?: (Spread & { unit: string })[]
  /** Models left out of the spreads per quantity: the delivered quantity is confirmed wrong. */
  doubtful?: number
}

export interface ResultsTable {
  methods: string[][]
  method_keys: string[]
  /** One page of the products matching the filter: `total` of them, `products` in the whole portfolio. */
  rows: ResultRow[]
  total: number
  offset: number
  limit: number
  products: number
  families: FamilySpread[]
  lead: string[] | null
  background: string
}

/** A model's binding as the canvas reads it (backend orchestration/bindings.py `of_model`). */
export interface ModelStanding {
  state: 'incomplete' | 'needs_review' | 'accepted' | 'stale'
  stale_reason: string | null
  portfolio: { id: string; name: string }
  product: { id: string; name: string | null }
}

export const reviewApi = {
  /** Every group's first page; with `group`, that group's page at `offset`; `limit: 0` reads the counts alone. */
  queue: (portfolioId: string, page: { group?: QueueGroup; offset?: number; limit?: number } = {}) => {
    const params = new URLSearchParams()
    for (const [k, v] of Object.entries(page)) if (v !== undefined) params.set(k, String(v))
    const qs = params.toString()
    return api<ReviewQueue>('GET', `${pf(portfolioId)}/review${qs ? `?${qs}` : ''}`)
  },
  /** The scores of these products; none asked for, none sent. More than one request takes are asked for in
   *  parts side by side (a pilot release of a large run names more pilots than that), and the parts add up. */
  scores: async (portfolioId: string, ids: string[]): Promise<Scores> => {
    if (!ids.length) return { scores: {}, methods: [] }
    const parts: string[][] = []
    for (let i = 0; i < ids.length; i += SCORES_AT_ONCE) parts.push(ids.slice(i, i + SCORES_AT_ONCE))
    const read = await Promise.all(
      parts.map((part) =>
        api<Scores>('GET', `${pf(portfolioId)}/scores?${new URLSearchParams(part.map((id) => ['ids', id]))}`)
      )
    )
    return { ...read[0], scores: Object.assign({}, ...read.map((r) => r.scores)) }
  },
  /** How many of the outdated models (these, or all of the portfolio's) would go back without a run. */
  backPreview: (portfolioId: string, ids?: string[]) =>
    api<BackPreview>(
      'GET',
      `${pf(portfolioId)}/back-to-review${ids ? `?${new URLSearchParams(ids.map((id) => ['ids', id]))}` : ''}`
    ),
  setThresholds: (portfolioId: string, t: Thresholds) =>
    api<{ thresholds: Thresholds }>('PUT', `${pf(portfolioId)}/review-settings`, t),
  /** Where a model stands in the portfolio a run built it for; `model: null` for one no run built. */
  modelStanding: (database: string) =>
    api<{ model: ModelStanding | null }>('GET', `${BASE}/model?${new URLSearchParams({ database })}`),
  /** In requests of at most ACCEPT_AT_ONCE, one after the other; the outcomes add up, and `onProgress` hears
   * how many were handled after each. */
  accept: async (
    portfolioId: string,
    bindingIds: string[],
    onlyGreen = false,
    onProgress?: (done: number, total: number) => void
  ) => {
    const out: { results: AcceptOutcome[]; accepted: number } = { results: [], accepted: 0 }
    for (let i = 0; i < bindingIds.length; i += ACCEPT_AT_ONCE) {
      onProgress?.(i, bindingIds.length)
      const part = await api<{ results: AcceptOutcome[]; accepted: number }>(
        'POST',
        `${pf(portfolioId)}/accept`,
        { binding_ids: bindingIds.slice(i, i + ACCEPT_AT_ONCE), only_green: onlyGreen }
      )
      out.results.push(...part.results)
      out.accepted += part.accepted
    }
    return out
  },
  answer: (
    portfolioId: string,
    groupId: string,
    answer: string,
    saveAsKnowledge: boolean,
    verdicts: Judgement[] = []
  ) =>
    api<{ answered: string[]; became: string; knowledge: { id: string } | null }>(
      'POST',
      `${pf(portfolioId)}/decisions/${encodeURIComponent(groupId)}/answer`,
      { answer, save_as_knowledge: saveAsKnowledge, verdicts }
    ),
  answerFamily: (portfolioId: string, groupId: string, action: 'move' | 'keep', family = '') =>
    api<{ answered: string[]; family: string; tasks: Array<{ task_id: string; to: string }> }>(
      'POST',
      `${pf(portfolioId)}/decisions/${encodeURIComponent(groupId)}/family`,
      { action, family }
    ),
  setSupplier: (
    productId: string,
    value: Pick<SupplierValue, 'value' | 'unit' | 'per' | 'method' | 'tolerance' | 'source' | 'boundary'>
  ) =>
    api<{ supplier: SupplierValue }>(
      'PUT',
      `${BASE}/products/${encodeURIComponent(productId)}/supplier-value`,
      value
    ),
  clearSupplier: (productId: string) =>
    api<{ supplier: null }>('DELETE', `${BASE}/products/${encodeURIComponent(productId)}/supplier-value`),
  /** Every product's result for one indicator (null: the lead one), for the chart. */
  resultsChart: (portfolioId: string, method: string | null) =>
    api<ResultsChartData>(
      'GET',
      `${pf(portfolioId)}/results/chart${method ? `?${new URLSearchParams({ method })}` : ''}`
    ),
  /** A page of the products with their results; `family: ''` = products without a family. The spread per
   * family and the indicators always cover the whole portfolio. */
  results: (
    portfolioId: string,
    page: { offset: number; limit: number; q?: string; family?: string | null }
  ) => {
    const params = new URLSearchParams({ offset: String(page.offset), limit: String(page.limit) })
    if (page.q?.trim()) params.set('q', page.q.trim())
    if (page.family !== null && page.family !== undefined) params.set('family', page.family)
    return api<ResultsTable>('GET', `${pf(portfolioId)}/results?${params}`)
  },
  /** The export: `long` one row per product and indicator, `wide` one row per product (backend
   * orchestration/results_export.py, versioned by `contract_version` in every row). */
  exportResults: (portfolioId: string, format: 'xlsx' | 'csv', layout: 'long' | 'wide') =>
    api<{
      filename: string
      base64: string
      mime: string
      contract_version: number
      layout: string
      rows: number
    }>('GET', `${pf(portfolioId)}/results/export?format=${format}&layout=${layout}`)
}

/** A method as the page names it: its last two parts, the whole in the title. */
export interface ResultPoint {
  product_id: string
  name: string
  family: string | null
  state: string
  light: Light | null
  model: string | null
  chat_id: string | null
  /** As built, in the chart's unit. */
  score: number
  per_quantity: { value: number; basis: string } | null
}

export interface ResultsChartData {
  methods: string[][]
  method_keys: string[]
  method: string | null
  unit: string
  products: number
  states: Record<string, number>
  lights: Partial<Record<Light, number>>
  points: ResultPoint[]
  /** Products whose result is in a unit the axis does not have. */
  other_unit: number
  ranges: { family: string; basis: string; low: number | null; high: number | null; studies: number }[]
}

export const methodName = (m: string[] | null | undefined): string =>
  m && m.length ? m.slice(-2).join(' › ') : ''

/** A result in three significant digits, small and large ones in exponent form. */
export function resultText(v: number | null | undefined): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return '—'
  const a = Math.abs(v)
  if (a !== 0 && (a < 1e-3 || a >= 1e5)) return v.toExponential(2)
  return Number(v.toPrecision(3)).toString()
}

export const LIGHT_LABEL: Record<Light, string> = { red: 'Red', yellow: 'Yellow', green: 'Green' }

/** The signals of the review priority, in a person's words. */
export const SIGNAL_LABEL: Record<string, string> = {
  gates: 'Checks gave up',
  health: 'Model health',
  review: 'Review findings left open',
  assumptions: 'Assumptions',
  mass: 'No product size',
  deviation: 'Deviations from the profile',
  run: 'How the build went',
  outlier: 'Outlier in its family',
  near_duplicate: 'Apart from its variant',
  reference: 'Off its references',
  reference_bonus: 'Inside its literature range',
  note: 'Note'
}
