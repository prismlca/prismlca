/**
 * What crosses the bridge between the orchestration page and the main process — the calls that need a
 * model (classifying products, proposing a column mapping, a batch run building models), and nothing
 * else: everything the page reads and writes otherwise goes to the backend's `/api/v1/orchestration`
 * routes directly.
 */

/** Where a classification run stands; sent as it goes (`orchestration:classify-progress`). */
export interface ClassifyProgress {
  done: number
  total: number
  proposed: number
  unclassifiable: number
}

export interface ClassifyResult extends ClassifyProgress {
  /** Said when the run stopped before the end: switched off, cost limit, provider error, stopped by you. */
  error?: string
}

/** What a run would cost, said on the button before anyone clicks it. */
export interface ClassifyEstimate {
  products: number
  model: string
  modelLabel: string
  /** Dollars, low to high; null when the model's price is not known here. */
  usd: { low: number; high: number } | null
  error?: string
}

/** What starting or resuming a batch run answers. */
export interface RunStart {
  runId?: string
  /** Products left out: their model is already built, waiting for review or accepted. */
  skipped?: number
  /** Why it did not start (the run may exist and wait, interrupted, for a resume). */
  error?: string
}

export interface MappingColumnSpec {
  field: string
  unit?: string
  level?: number
}

/** One column as the mapping proposal sees it: its label and a few values. */
export interface MappingColumnSample {
  key: string
  examples: string[]
}

export interface MappingAdvice {
  columns: Record<string, MappingColumnSpec>
  key: string[]
  error?: string
}

/** The product fields a column can feed, in the order the mapping offers them. The backend checks the
 *  same list (orchestration/normalize.py); a field added there is added here. */
export const PRODUCT_FIELDS = [
  { id: 'name', label: 'Product name', kind: 'text' },
  { id: 'brand', label: 'Brand', kind: 'text' },
  { id: 'article_no', label: 'Article number', kind: 'text' },
  { id: 'gtin', label: 'GTIN / EAN', kind: 'text' },
  { id: 'category', label: 'Category', kind: 'category' },
  { id: 'mass_net', label: 'Net mass', kind: 'mass' },
  { id: 'mass_gross', label: 'Gross mass', kind: 'mass' },
  { id: 'volume', label: 'Volume', kind: 'volume' },
  { id: 'description', label: 'Description', kind: 'text' },
  { id: 'ingredients', label: 'Ingredients', kind: 'text' },
  { id: 'materials', label: 'Materials', kind: 'text' },
  { id: 'packaging', label: 'Packaging', kind: 'text' },
  { id: 'dimensions', label: 'Dimensions', kind: 'text' },
  { id: 'origin_country', label: 'Country of origin', kind: 'text' },
  { id: 'manufacturer', label: 'Manufacturer', kind: 'text' },
  { id: 'url', label: 'Link', kind: 'text' }
] as const

export type ProductFieldId = (typeof PRODUCT_FIELDS)[number]['id']

/** Besides a field, a column can be kept as a free extra field or left out. */
export const EXTRA_FIELD = 'extra'
export const IGNORE_FIELD = 'ignore'

export const MASS_UNITS = ['mg', 'g', 'kg', 't', 'lb', 'oz'] as const
export const VOLUME_UNITS = ['ml', 'cl', 'dl', 'l', 'm3'] as const
export const MAX_CATEGORY_LEVELS = 6
