/** The orchestration page's calls to the backend (`/api/v1/orchestration`), typed. */
import type { ProductPhotoState } from './photosApi'
import { api } from '../../lib/api'
import type { MappingColumnSpec, NumberFormat, PathOrder } from '../../../../shared/orchestration'
import type { ProductDoubt } from './doubtsApi'

export type Classification = 'pending' | 'proposed' | 'confirmed' | 'unclassifiable'
export const CLASSIFICATIONS: Classification[] = ['pending', 'proposed', 'confirmed', 'unclassifiable']

export interface SourceInfo {
  id: string
  label: string
  adapter: string
  products: number
  last_import: {
    taken_at: string
    origin: { file?: string; sheet?: string | null }
    stats: Record<string, number>
  } | null
}

export interface Portfolio {
  id: string
  name: string
  created_at: string
  products: number
  missing: number
  /** Products whose name or category changed since their family was set (backend family_behind.py). */
  family_behind?: number
  classification: Record<Classification, number>
  sources: SourceInfo[]
  /** How many versions of it are saved. */
  versions?: number
}

/** Sorting a portfolio's models into folders of the model list by its tree (backend orchestration/filing.py). */
export interface FolderSorting {
  /** The portfolio's folder, by its name now. */
  folder: string
  /** All models built for the portfolio. */
  models: number
  moved: number
  /** In folders outside the portfolio's, where a person put them: they stay. */
  elsewhere: number
  /** Their place in the tree lies deeper than folders go. */
  higher: number
  /** Folders made, renamed after their node, and removed because they are empty. */
  made: number
  renamed: number
  removed: number
  /** Folders put back into the one they were in, which someone had deleted. */
  put_back: number
}

export interface Quantity {
  value: number
  unit: string
}

/** A model built as the pilot of a family: which family, in which run, and why it was chosen. */
export interface PilotMark {
  family: string
  run: string
  why: string | null
}

export interface ProductRow {
  id: string
  key: string
  name: string | null
  brand: string | null
  category: string[]
  mass_net: Quantity | null
  volume: Quantity | null
  /** The content declared as an area (in m²) or a length (in m): floor tiles, foil sold by the metre. */
  area?: Quantity | null
  length?: Quantity | null
  /** The content declared as a count (20 wash loads), when the data give neither mass nor volume. */
  count?: Quantity | null
  family: string | null
  /** What the family was set on, when a delivery changed the name or category since; null otherwise. */
  family_since?: { name: string | null; category: string[] } | null
  classification: Classification
  classification_note: string | null
  near_duplicate_of: string | null
  delivery: 'present' | 'missing'
  node_id: string | null
  node_origin: 'import' | 'classify' | 'user' | null
  revisions: number
  revised_at: string | null
  source: string
  /** The model a batch run built for the product, and where it stands; null before any run. */
  model: { database: string; state: string; stale_reason?: string | null } | null
  /** Set when that model was built as its family's pilot; the list says it, a product's detail does not. */
  pilot?: PilotMark | null
}

export interface FieldChange {
  field: string
  before: unknown
  after: unknown
}

export interface ProductDetail extends ProductRow {
  fields: Record<string, unknown>
  provenance: Record<
    string,
    {
      column?: string
      columns?: string[]
      missing?: boolean
      problem?: string
      from?: string
      converted?: string
      /** The column the value's unit was read from, when it stands in one of its own. */
      unit_column?: string
      /** For a cell that reads either way ("1.000 g"): the number format it was read with. */
      number_format?: NumberFormat
    }
  >
  raw: Record<string, unknown>
  /** What was said of delivered values that look wrong; the fields stay as delivered. */
  doubts?: ProductDoubt[]
  /** What no model sees: the sales figures and the private columns. */
  confidential?: {
    revenue?: { value: number; unit: string | null }
    units?: { value: number; unit: string | null }
    columns: Record<string, string | null>
  }
  /** Its photo; null when no list ever gave one. */
  photo?: ProductPhotoState | null
  history: { rev: number; id: string; taken_at: string; file?: string; changes: FieldChange[] }[]
  duplicate: { id: string; key: string; name: string | null } | null
}

export interface TreeNode {
  id: string
  parent_id: string | null
  name: string
  family_key: string | null
  products: number
  own: boolean
}

export interface ColumnInfo {
  key: string
  position: string
  examples: string[]
  filled: number
  unique: boolean
  gtin: boolean
  kind: string | null
  /** Whether nearly all cells are numbers without a unit. */
  bare: boolean
  /** Whether nearly all cells are units, most of them of a mass, volume, area or length. */
  units: boolean
  /** Which end of the paths in the cells reads as the top level; null when no cell holds a path. */
  path_order: PathOrder | null
  /** The first cell holding a path, its segments as written; null when none does. */
  path_example: string[] | null
  numbers: ColumnNumbers
  /** The same for the column as a supplier value: only cells that are a number alone, negative ones too. */
  supplier_numbers: ColumnNumbers
  /** The same for the column as a sales figure: a number with or without a currency or unit. */
  sales_numbers: ColumnNumbers
  /** Whether most cells are figures of no measured kind: what sales figures look like. */
  figures: boolean
}

/** What a column's text cells show about their decimal sign, over all of them. */
export interface ColumnNumbers {
  /** The signs some cell shows: one settles the column, two contradict each other. */
  shows: NumberFormat[]
  examples: Record<NumberFormat, string[]>
  /** How many cells read either way ("1.000"). */
  ambiguous: number
  /** Some of those, with the number each sign makes of them. */
  readings: { text: string; unit: string | null; decimal_comma: number; decimal_point: number }[]
}

/** Why the number format of a column of numbers is proposed, or that it was dropped: this file contradicts the
 *  answer the last delivery was read with. */
export type NumberWhy = 'previous' | 'data' | 'changed'

export interface Mapping {
  sheet: string | null
  columns: Record<string, MappingColumnSpec>
  key: string[]
}

export interface Inspection {
  upload_id: string
  file: string
  kind: 'xlsx' | 'csv'
  sheets: string[]
  sheet: string | null
  records: number
  columns: ColumnInfo[]
  suggestion: Mapping & {
    why: Record<string, string>
    number_why: Record<string, NumberWhy>
    /** Quantity column → the unit column it had last time, which this file does not have. */
    lost_units?: Record<string, string>
  }
}

export interface ImportStats {
  rows: number
  new: number
  changed: number
  unchanged: number
  reappeared: number
  missing: number
  invalid: number
  warnings: number
  /** Products whose sales figures the import sets or changes: no change of the product. */
  sales?: number
  /** Rows with a photo's address; null when the delivery has no column for one. */
  photos?: number | null
}

/** The supplier columns of an import: how many values it took, and the ones it did not with their reason. */
export interface SupplierImport {
  written: number
  skipped: number
  skipped_rows: { row: number; key: string; why: string }[]
}

export interface Preview {
  stats: ImportStats
  /** How many changed products get a new name or category and keep their family. */
  kept_families?: number
  /** The columns kept from every model, and those of them that were product data until now. */
  private?: string[]
  withdrawn?: string[]
  key: string[]
  new: { row: number; key: string; name: string | null }[]
  changed: {
    product_id: string
    row: number
    key: string
    name: string | null
    changes: FieldChange[]
    reappeared: boolean
    /** Its family, when its name or category changes: the import keeps it. */
    kept_family?: string | null
  }[]
  reappeared: { product_id: string; key: string; name: string | null }[]
  missing: { product_id: string; key: string; name: string | null }[]
  invalid: { row: number; key: string | null; reasons: string[] }[]
  warnings: { row: number; key: string | null; field: string; message: string }[]
  /** Contents read as counts, areas or lengths, by kind and unit (as the cells first write it), with the rows
   *  and up to three of the cells as written. */
  counted?: {
    kind?: 'count' | 'area' | 'length'
    unit: string
    rows: number
    examples?: { row: number; text: string }[]
  }[]
}

export interface Revision {
  rev: number
  created_at: string
  created_by: string
}

export interface ProfileBody {
  purpose: string
  background: { database: string }
  methods: string[][]
  method_family: string
  functional_unit: { primary: string; secondary: string }
  boundary: string
  stages: string[]
  electricity: string
  transport_defaults: { distribution_km: number; mode: string }
  country_of_sale: string
  allowed_sources: string[]
  web_research: boolean
  roles: Record<'classify' | 'pilot' | 'follower' | 'review', string> & { research?: string }
  concurrency: number
  budget_usd: number
  cost_cap_per_product_usd: { pilot: number; follower: number }
  pilots_per_family?: number
  best_seller_by?: 'units' | 'revenue'
  pilot_release?: 'manual' | 'automatic'
  followers_start?: 'copy' | 'new'
  share_precedents?: boolean
  /** Research each pilot family's literature range before the pilots start. */
  reference_research?: boolean
  done: { methods_computed: string; health_errors: number; review: 'required' | 'optional' }
  [key: string]: unknown
}

/** A profile or rule revision written: its number, whether it is new, and how many models it made outdated. */
export interface Written {
  rev: number
  created: boolean
  outdated: number
}

export interface ProfileState {
  rev: number
  body: ProfileBody
  history: Revision[]
  warnings: string[]
}

export interface RulesState {
  rev: number
  skills: { id: string; name: string; sha256: string; state: 'same' | 'changed' | 'gone' }[]
  rules: { id: string; text: string }[]
  history: Revision[]
}

const BASE = '/api/v1/orchestration'
const P = (id: string): string => `${BASE}/portfolios/${encodeURIComponent(id)}`

/** What the orchestration data takes on disk (backend orchestration/storage.py), in bytes. */
export interface StorageSummary {
  exists: boolean
  total_bytes: number
  database: { bytes: number }
  backups: { bytes: number; count: number; freed: number }
  sources: { bytes: number; count: number }
  pending: { bytes: number; count: number }
  /** Saved versions of the portfolios: part of the database's bytes, never freed here. */
  /** The saved product photos. */
  photos?: { bytes: number; count: number }
  versions: { bytes: number; count: number }
  free: { bytes: number; backups: number; originals: number; pending: number; leftovers: number }
  rules: { backup_days: number; originals_per_source: number; pending_hours: number }
}

/** What the product table filters by. */
export interface ProductQuery {
  node?: string | null
  q?: string
  classification?: Classification | null
  delivery?: 'present' | 'missing' | null
  /** Only products whose name or category changed since their family was set. */
  family_behind?: true | null
  /** Only products whose model was built as its family's pilot. */
  pilots?: true | null
  sort?: 'name' | 'key' | 'family' | 'classification'
}

export const orch = {
  portfolios: () => api<{ exists: boolean; portfolios: Portfolio[] }>('GET', `${BASE}/portfolios`),
  createPortfolio: (name: string) =>
    api<{ id: string; name: string }>('POST', `${BASE}/portfolios`, { name }),
  renamePortfolio: (id: string, name: string) => api('POST', P(id), { name }),
  deletePortfolio: (id: string) => api('POST', `${P(id)}/delete`),

  upload: (id: string, file: string, dataB64: string) =>
    api<{ upload_id: string }>('POST', `${P(id)}/uploads`, { file, data_b64: dataB64 }),
  inspect: (id: string, uploadId: string, sheet: string | null, sourceId: string | null) =>
    api<Inspection>('POST', `${P(id)}/inspect`, { upload_id: uploadId, sheet, source_id: sourceId }),
  preview: (id: string, uploadId: string, sourceId: string | null, mapping: Mapping) =>
    api<Preview>('POST', `${P(id)}/preview`, { upload_id: uploadId, source_id: sourceId, mapping }),
  commit: (id: string, uploadId: string, sourceId: string | null, label: string | null, mapping: Mapping) =>
    api<{ source_id: string; stats: ImportStats; supplier?: SupplierImport | null }>(
      'POST',
      `${P(id)}/import`,
      {
        upload_id: uploadId,
        source_id: sourceId,
        label,
        mapping
      }
    ),

  products: (id: string, q: ProductQuery & { offset?: number; limit?: number }) => {
    const params = new URLSearchParams()
    for (const [k, v] of Object.entries(q))
      if (v !== undefined && v !== null && v !== '') params.set(k, String(v))
    return api<{ total: number; offset: number; products: ProductRow[] }>(
      'GET',
      `${P(id)}/products?${params}`
    )
  },
  /** The ids of every product the filter matches (up to 20 000): "select all matching". */
  productIds: (id: string, q: ProductQuery) => {
    const params = new URLSearchParams({ ids_only: 'true' })
    for (const [k, v] of Object.entries(q))
      if (v !== undefined && v !== null && v !== '') params.set(k, String(v))
    return api<{ total: number; ids: string[] }>('GET', `${P(id)}/products?${params}`)
  },
  product: (id: string, productId: string) =>
    api<ProductDetail>('GET', `${P(id)}/products/${encodeURIComponent(productId)}`),
  move: (id: string, productIds: string[], nodeId: string | null) =>
    api<{ moved: number }>('POST', `${P(id)}/products/move`, { product_ids: productIds, node_id: nodeId }),
  tree: (id: string) => api<{ nodes: TreeNode[]; unplaced: number }>('GET', `${P(id)}/tree`),
  editTree: (
    id: string,
    body: {
      action: 'create' | 'rename' | 'remove'
      node_id?: string
      parent_id?: string | null
      name?: string
    }
  ) => api<{ id: string }>('POST', `${P(id)}/tree`, body),
  /** What sorting the models into folders by the tree would change, and doing it. */
  sortPreview: (id: string) => api<FolderSorting>('GET', `${P(id)}/folder`),
  sortIntoFolders: (id: string) => api<FolderSorting>('POST', `${P(id)}/folder/sort`),

  confirm: (id: string, productIds: string[] | null) =>
    api<{ confirmed: number }>('POST', `${P(id)}/classify/confirm`, { product_ids: productIds }),
  decide: (
    id: string,
    productIds: string[],
    family: string | null,
    state: 'confirmed' | 'unclassifiable' | 'pending'
  ) => api('POST', `${P(id)}/classify/decide`, { product_ids: productIds, family, state }),
  families: (id: string) =>
    api<{ families: { name: string; products: number }[] }>('GET', `${P(id)}/families`),

  profile: (id: string) => api<ProfileState>('GET', `${P(id)}/profile`),
  /** Without `confirm`, a change that would make models outdated is refused with their count (outdateQuestion.ts). */
  writeProfile: (id: string, body: ProfileBody, confirm = false) =>
    api<Written>('POST', `${P(id)}/profile`, { body, confirm }),
  rules: (id: string) => api<RulesState>('GET', `${P(id)}/rules`),
  writeRules: (
    id: string,
    skills: string[],
    rules: { id?: string; text: string }[],
    refresh = false,
    confirm = false
  ) => api<Written>('POST', `${P(id)}/rules`, { skills, rules, refresh, confirm }),

  dataState: () => api<{ exists: boolean }>('GET', `${BASE}/data`),
  storage: () => api<StorageSummary>('GET', `${BASE}/storage`),
  freeStorage: () => api<StorageSummary['free']>('POST', `${BASE}/storage/free`),
  removeData: () => api<{ removed: boolean }>('POST', `${BASE}/data/remove`)
}

/** A quantity as the table shows it: "0.25 l", "1.2 kg", "20 Wl". */
export function quantityText(q: Quantity | null | undefined): string {
  if (!q) return ''
  return `${Number(q.value.toPrecision(6))} ${q.unit}`
}

/** A file read as base64 without its data-URL prefix, the way the upload route takes it. */
/** A stored timestamp (UTC, ISO) as this computer's local date, or date and time: `2026-12-05 21:04`. */
export function localTime(iso: string, withTime = true): string {
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return iso.slice(0, withTime ? 16 : 10).replace('T', ' ')
  const two = (n: number): string => String(n).padStart(2, '0')
  const day = `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`
  return withTime ? `${day} ${two(d.getHours())}:${two(d.getMinutes())}` : day
}

export function readBase64(file: File): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader()
    reader.onload = () => {
      const url = String(reader.result ?? '')
      resolve(url.slice(url.indexOf(',') + 1))
    }
    reader.onerror = () => reject(reader.error ?? new Error('The file could not be read.'))
    reader.readAsDataURL(file)
  })
}
