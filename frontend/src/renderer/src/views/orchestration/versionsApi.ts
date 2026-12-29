/**
 * The saved versions of a portfolio (backend orchestration/versions.py, version_view.py, version_compare.py). Every
 * answer about a version comes from the version, never from the portfolio as it is now.
 */
import { api } from '../../lib/api'
import type { FieldChange } from './api'

export interface VersionHead {
  id: string
  name: string
  note: string
  created_at: string
  /** The version of PrismLCA that saved it. */
  program: string
  /** Products by the state they stood at. */
  counts: Record<string, number>
}

export interface VersionRow extends VersionHead {
  products: number
  /** Products with a finished model. */
  models: number
  /** What only this version holds of its models: what deleting it gives back. */
  bytes: number
}

export interface VersionList {
  versions: VersionRow[]
  /** Finished models of the portfolio now. */
  models: number
  /** Whether one of them changed since the last version. */
  changed: boolean
}

export interface StoredResult {
  score: number | null
  unit: string | null
}

export interface StoredReference {
  code?: string | null
  amount?: number | null
  unit?: string | null
  name?: string | null
}

/** Whether results are of the model as it stood: `earlier` when it changed after its last calculation. */
export type Calculated = 'current' | 'earlier' | 'unknown'

export interface VersionProductRow {
  product_id: string
  key: string
  name: string | null
  family: string | null
  state: string
  model: string | null
  calculated: Calculated | null
  reference: StoredReference | null
  results: Record<string, StoredResult>
  why_empty: string | null
  delivery: string
}

export interface VersionTable extends VersionHead {
  method_keys: string[]
  lead: string | null
  products: number
  total: number
  families: string[]
  /** Columns made private since, whose values are gone from the version too. */
  withdrawn: string[]
  rows: VersionProductRow[]
}

export interface StoredExchange {
  name: string | null
  product: string | null
  unit: string | null
  location: string | null
  categories: string[]
  type: string
  amount: number | null
  formula: string | null
  comment: string | null
  /** The database it comes from; null for the model itself. */
  database: string | null
}

export interface StoredProcess {
  code: string
  name: string | null
  product: string | null
  unit: string | null
  location: string | null
  comment: string | null
  exchanges: StoredExchange[]
}

export interface StoredModel {
  model: string
  processes: StoredProcess[]
  /** Processes of other databases that can change, as they were. */
  linked: { database: string; processes: StoredProcess[] }[]
  parameters: {
    name: string
    amount: number | null
    formula: string | null
    unit: string | null
    description: string | null
  }[]
  /** Entries of its research log. */
  research: number
}

export interface VersionProduct extends VersionProductRow {
  version: VersionHead
  method_keys: string[]
  fields: Record<string, unknown>
  /** The product data the model was built on, when they were older. */
  built_fields?: Record<string, unknown> | null
  place: string[] | null
  stale_reason: string | null
  accepted_at: string | null
  background: { database: string; release: Record<string, unknown> | null } | null
  basis: {
    profile_revision: number
    functional_unit: { primary?: string; secondary?: string } | null
    boundary: string | null
    stages: string[] | null
  } | null
  assumptions: { id: string; statement: string; value?: unknown; unit?: string; basis?: string }[]
  knowledge: { id: string; version: number; topic: string | null; statement: string | null }[]
  withdrawn: string[] | null
  content: StoredModel | null
}

export interface ComparedResult {
  before: number | null
  after: number | null
  unit: string | null
  after_unit?: string | null
  /** null where the two numbers do not mean the same thing; `why` says so. */
  difference: number | null
  relative: number | null
  why: string | null
}

export interface ComparedRow {
  product_id: string
  key: string
  name: string | null
  family: string | null
  status: 'both' | 'new' | 'gone' | 'absent'
  states: [string | null, string | null]
  calculated: [Calculated | null, Calculated | null]
  fields: FieldChange[]
  model: 'added' | 'removed' | 'changed' | 'same' | 'unknown' | null
  results: Record<string, ComparedResult>
  background: string | null
}

export interface Comparison {
  id: string
  sides: { id: string; name: string; at: string }[]
  method_keys: string[]
  counts: { products: number; new: number; gone: number; data: number; models: number; same: number }
  rows: ComparedRow[]
  total: number
}

/** The other side of a comparison that is no version: the portfolio as it is now. */
export const TODAY = 'today'

const BASE = '/api/v1/orchestration'
const of = (portfolioId: string): string => `${BASE}/portfolios/${encodeURIComponent(portfolioId)}/versions`
const one = (versionId: string): string => `${BASE}/versions/${encodeURIComponent(versionId)}`

interface PageOf {
  offset: number
  limit: number
}

export const versionsApi = {
  list: (portfolioId: string) => api<VersionList>('GET', of(portfolioId)),
  save: (portfolioId: string, name: string, note: string) =>
    api<VersionRow & { unreadable: string[] }>('POST', of(portfolioId), { name, note }),
  progress: () => api<{ saving: boolean; done: number; total: number }>('GET', `${BASE}/versions/progress`),
  edit: (versionId: string, name: string, note: string) =>
    api<VersionRow>('POST', one(versionId), { name, note }),
  delete: (versionId: string) => api('POST', `${one(versionId)}/delete`),
  table: (versionId: string, q: PageOf & { q: string; family: string | null }) => {
    const params = new URLSearchParams({ offset: String(q.offset), limit: String(q.limit) })
    if (q.q) params.set('q', q.q)
    if (q.family !== null) params.set('family', q.family)
    return api<VersionTable>('GET', `${one(versionId)}?${params}`)
  },
  product: (versionId: string, productId: string) =>
    api<VersionProduct>('GET', `${one(versionId)}/products/${encodeURIComponent(productId)}`),
  compare: (versionId: string, other: string) =>
    api<Comparison>('GET', `${one(versionId)}/compare?${new URLSearchParams({ other })}`),
  comparison: (id: string, q: PageOf & { q: string; everything: boolean }) => {
    const params = new URLSearchParams({
      offset: String(q.offset),
      limit: String(q.limit),
      everything: String(q.everything)
    })
    if (q.q) params.set('q', q.q)
    return api<Comparison>('GET', `${BASE}/comparisons/${encodeURIComponent(id)}?${params}`)
  }
}
