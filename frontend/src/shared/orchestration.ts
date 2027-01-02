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

/** Where fetching product photos stands; sent as it goes (`orchestration:photos:progress`). */
export interface PhotoFetchProgress {
  portfolioId: string
  done: number
  total: number
  saved: number
  failed: number
}

export interface PhotoFetchResult extends PhotoFetchProgress {
  /** Why photos are left waiting: switched off, stopped, a server that keeps failing, a batch run at work. */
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

/** What a pre-check says of a knowledge entry for one model: it would change it, or not and why, or it cannot tell. */
export type PrecheckResult = 'needs_work' | 'satisfied' | 'not_applicable' | 'unclear'

/** Where the pre-check of a knowledge re-check stands; sent as it goes (`orchestration:precheck-progress`). */
export interface PrecheckProgress {
  orderId: string
  done: number
  total: number
}

export interface PrecheckOutcome extends PrecheckProgress {
  spentUsd: number
  /** Why models are left without a verdict: stopped, cost limit, a provider error, a model changed meanwhile. */
  error?: string
}

/** What a pre-check would ask and cost, said before it starts. */
export interface PrecheckEstimate {
  /** The models with an entry that has no verdict yet. */
  targets: number
  modelLabel: string
  /** Dollars, low to high; null when the model's price is not known here. */
  usd: { low: number; high: number } | null
  error?: string
}

/** Where sorting the knowledge entries by family stands; sent as it goes (`orchestration:sorting-progress`). */
export interface SortingProgress {
  portfolioId: string
  /** Questions answered, of those that were open. */
  done: number
  total: number
}

export interface SortingOutcome extends SortingProgress {
  spentUsd: number
  /** Why entries are left unsorted: stopped, cost limit, a provider error, an unreadable reply. */
  error?: string
}

/** What sorting the open entries would ask and cost, said before it starts. */
export interface SortingEstimate {
  entries: number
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

/** The pilots a person chose for a family, first the one built first (backend pilot_choice.py). */
export interface PilotChoice {
  family: string
  product_ids: string[]
}

/** What the start dialog said a run would build; the start is refused when it would build something else by now. */
export interface RunShown {
  products: number
  /** The pilots' product ids, as the preview lists them. */
  pilots: string[]
}

/** A family whose pilots can be chosen before a run: its products in the run, and the pilots suggested for it. */
export interface ChoosableFamily {
  family: string
  suggested: string[]
  products: Array<{
    id: string
    name: string | null
    key: string | null
    size: { value: number; unit: string } | null
  }>
}

/** What a run of the chosen products would hold back, said before it starts. */
export interface RunPreview {
  products: number
  /** Products built at a time: the profile's, never more than there are products. */
  workers: number
  /** The profile's budget; 0 when it names none. */
  budgetUsd: number
  /** A product's cost cap. */
  capUsd: number
  /** What each product in work holds back beyond its cap, for requests still in flight when the cap trips. */
  surchargeUsd: number
  /** How far over its budget the run can end at most: every worker's surcharge at once. */
  overrunUsd: number
  /** Where the surcharge comes from: the dearest request the portfolio's runs have booked, from how many;
   *  without any, a tenth of the cap. */
  dearestUsd: number
  requests: number
  /** The pilots built first, per family not released before, and how many products follow them. */
  pilots?: Array<{ product_id: string; product: string | null; family: string | null; reason: string }>
  followers?: number
  /** The families whose pilots a person can choose, and how many one may have. */
  families?: ChoosableFamily[]
  maxPilots?: number
  /** Selected products the run does not take; `products` counts the others. */
  leftOut?: number
  /** Who releases a family once its pilots are built: a person, or the run itself. */
  pilotRelease?: 'manual' | 'automatic'
  /** A follower's cost cap (the profile's, else a pilot's). */
  followerCapUsd?: number
  /** Where a product's cap comes from: the profile, or the default because the profile sets none (0). */
  capSource?: 'profile' | 'default'
  /** Where a follower's cap comes from: the profile's for followers, a pilot's, or the default. */
  followerCapSource?: 'profile' | 'pilot' | 'default'
  /** The literature research the run does first, where its profile asks for it. */
  research?: ResearchPreview
  error?: string
}

/** What a literature research would send and spend, said before anything is sent: each family exactly as the search
 *  is told of it, or why it is left out. */
export interface ResearchPreview {
  families: Array<{ family: string; asked: ResearchAsked; why: string | null }>
  /** What all of them together are expected to cost, and what one may spend at most. */
  estimateUsd: { low: number; high: number }
  capUsd: number
  /** Why nothing would be researched although the profile asks for it (web search off in Settings), or null. */
  off: string | null
}

/** What the search is told of a family (backend references.py ``describe``): no brand, no product name. */
export interface ResearchAsked {
  product_kind: string
  sizes: string[]
  bases: string[]
  indicator: string
  unit: string
  boundary: string
  stages: string[]
  country: string
}

/** What starting a work order — or running its answered targets — would hand out and hold back, said before it
 *  starts. `products` counts the targets an AI worker changes; only they cost money. */
/** What a work order's start showed before it was confirmed: targets for an AI worker, and the run's targets in
 *  all. The start is refused when either has grown since. */
export interface StartShown {
  ai: number
  queued: number
}

export interface WorkOrderPreview extends RunPreview {
  /** Targets the run carries out step by step from the plan: no AI, no cost. */
  planned: number
  /** Targets that end at once: skipped, unchanged, waiting for a decision, or held by a run not ended. */
  ending: number
  /** The model the AI workers change the models with, as the app lists it. */
  modelLabel: string
}

/** What asking for a filter or a plan costs: one request to the chat model, one more after a refusal at most. */
export interface ProposalEstimate {
  model: string
  modelLabel: string
  /** Dollars, low to high; null when the model's price is not known here. */
  filterUsd: { low: number; high: number } | null
  planUsd: { low: number; high: number } | null
  error?: string
}

/** What cancelling the rest of a run for a new one answers: the products it had left to build. */
export interface RunLeft {
  productIds?: string[]
  error?: string
}

/** What a pilot's reviewer said against an entry the pilot wrote (backend orchestration/entry_objections.py). */
export interface EntryObjection {
  /** The version the reviewer read. */
  version: number
  /** The run's setting it breaks. */
  setting: string
  /** The entry's words the reviewer quotes. */
  words: string
  /** Why the pilot left the entry as it was; empty when it gave no reason. */
  reason: string
  product: string | null
  /** The entry still reads as the reviewer read it. */
  open: boolean
}

/** A knowledge entry as the pilot release shows it (backend orchestration/knowledge.py `entry_of`). */
export interface PilotEntry {
  id: string
  version: number
  topic: string
  statement: string
  scope: Record<string, string>
  key?: string | null
  value?: number | null
  unit?: string | null
  estimated?: boolean
  basis?: string
  /** The datasets its statement and basis cite by code, by name (backend cited_datasets.py). */
  datasets?: Record<string, { name: string; location?: string | null }>
  objection?: EntryObjection
}

/** A run's pilots per family, with what they wrote: what a person sees before releasing a family. */
/** A pilot named beside what its reviewer wrote about the run's settings. */
interface DoubtPilot {
  task_id: string
  product: string | null
  family: string | null
}

/** What the pilots' reviewers doubted about the run's settings (backend orchestration/setting_doubts.py). */
export interface SettingDoubtsSummary {
  /** The run's pilots, and those whose review was read — with doubts or without. */
  pilots: number
  read: number
  /** One group per setting a reviewer doubted, most-named first. */
  settings: Array<{
    name: string
    tags: string[]
    pilots: Array<DoubtPilot & { doubts: Array<{ text: string; also: string[] }> }>
  }>
  /** Doubts no tag places, in the reviewer's words, per pilot. */
  untagged: Array<DoubtPilot & { doubts: string[] }>
  /** Pilots whose review could not be read: no_review | cut_off | too_long | unreadable | empty_line. */
  unread: Array<DoubtPilot & { why: string }>
}

export interface PilotSummary {
  run_id: string
  phase: string
  state: string
  waiting_for_release: boolean
  /** The run releases its families itself (the profile's "Release pilots"). */
  automatic?: boolean
  spent_usd: number
  /** The roles' models of the run's own profile (frozen when the run was created). */
  roles?: { pilot?: string; follower?: string; review?: string }
  families: Array<{
    family: string | null
    released: boolean
    /** Who released it: 'auto' for the run itself. */
    released_by?: string | null
    /** Where a family not released stands: a pilot still to be built (open), all ended well (ready), one did not
     *  (held, with why), or left out by a person. */
    standing?: 'open' | 'ready' | 'held' | 'left_out' | null
    reasons?: Array<{ task_id: string; product: string | null; why: string }>
    followers: number
    knowledge: PilotEntry[]
    /** The family's literature range that fits the run's profile, shown beside the pilots; never a target. */
    literature?: {
      ranges: Array<{ basis: string; low: number; high: number; n: number; unit: string }>
    } | null
    /** When the family as a whole lies off its anchors. */
    anchor_hint?: { detail: string } | null
    pilots: Array<{
      task_id: string
      /** The product, for its review score and light. */
      product_id: string
      product: string | null
      state: string
      result: string | null
      note: string | null
      database: string | null
      chat_id: string | null
      binding_state: string | null
      cost_usd: number
      /** What it had cost before it was first sent back for revision: what a follower's cost is read from. */
      built_cost_usd?: number
      /** Whether it can be sent back for revision (backend pilot_revision.py). */
      revise?: PilotRevise
      models: string[]
      /** The worker's own requests, for the forecast; the main process keeps them to itself. */
      main_requests?: Array<{
        model: string
        prompt: number
        cached: number
        completion: number
        cost_usd: number
      }>
      reason: string | null
      finish_status: string | null
      /** What its worker had doubts about; absent or null for a finish from before there were any. */
      concerns?: string[] | null
      self_score: number | null
      summary: string | null
      /** The blocking findings its last AI review left open, in the reviewer's words. */
      blocking?: string[]
      /** The pilot's result per kg, l or counted unit, with its checks against the references. */
      built?: {
        per_quantity: { value: number; basis: string } | null
        /** Why there is none, when the delivered quantity is confirmed wrong. */
        quantity_doubt?: string | null
        lead_result?: { score: number | null; unit: string } | null
        checks: Partial<
          Record<'supplier' | 'anchor' | 'literature', { kind: string; state: string; detail: string }>
        > | null
      } | null
    }>
  }>
  /** Absent from a backend before it read them. */
  setting_doubts?: SettingDoubtsSummary
}

/** What the release may do with a pilot beside releasing its family: send it back. */
export interface PilotRevise {
  /** Why it cannot be sent back, or null when it can. */
  refused: string | null
  /** Knowledge entries it used have changed: it can go back without a note. */
  outdated: boolean
  /** Sent back, and its worker is not done yet. */
  open: boolean
  /** What was asked of it before, oldest first; a null note: only brought up to date. */
  revisions: Array<{ at: string; note: string | null }>
}

/** What the followers would cost, read from what the pilots cost (main/orchestration/forecast.ts). */
export interface RunForecast {
  families: Array<{ family: string | null; followers: number; perFollowerUsd: number | null }>
  /** What the followers are expected to cost; null when the pilots' costs cannot be carried over. */
  expectedUsd: number | null
  /** What they may cost at most: each at its cap. */
  worstUsd: number
  /** What one pilot sent back for revision may cost: a pilot's cap, anew. */
  pilotCapUsd?: number
  /** What the run's budget has left; null when it has none. */
  leftUsd: number | null
  /** One sentence on how the expectation was made, or why there is none. */
  basis: string
}

/** What a person decides on a family: release it, leave it out, or send pilots of it back for revision. */
export type ReleaseDecision =
  | { family: string | null; release: boolean; playbook?: string; revise?: undefined }
  | { family: string | null; revise: Array<{ task_id: string; note: string }>; release?: undefined }

/** Where a product in work stands, as the run's board shows it. */
export type WorkerStep =
  | 'provisioning'
  | 'working'
  | 'checking'
  | 'publishing'
  | 'waiting for budget'
  | 'stopping'
  | 'handing over'

/** Products a batch run builds at a time at most, whatever its profile says (the backend refuses more:
 *  orchestration/profile_format.py, MAX_CONCURRENCY). */
export const MAX_WORKERS = 12

/** The run this process works on, as it is now — what the backend's records cannot say yet. */
export interface RunLive {
  runId: string
  title: string
  /** working: takes products; pausing: no new attempt, the ones in flight end; stopping: stopped now;
   *  cancelling: what waits is cancelled, the ones in flight end. */
  phase: 'working' | 'pausing' | 'stopping' | 'cancelling'
  /** Why it pauses or stops, while it does. */
  why: string | null
  /** Products at a time: as started, and now (fewer after the provider was overloaded). */
  workers: { started: number; now: number }
  provider: string
  /** How long requests to the provider wait now, after it refused one. */
  providerPauseMs: number
  budget: { usd: number; spent: number; heldBack: number; surcharge: number }
  products: Array<{
    taskId: string
    product: string
    chatId: string | null
    database: string | null
    step: WorkerStep
    since: number
    costUsd: number
  }>
  /** Products the budget sent back to the queue: each starts once the products being built leave room for
   *  its cap and margin. */
  waitingForBudget: string[]
  /** Families whose literature range is being researched before the pilots start. */
  researching?: string[]
  /** Questions open of the sorting of knowledge entries by family (main/orchestration/knowledgeSorting.ts). */
  sorting?: number
}

/** Which end of a category path written into one cell is the top level (backend orchestration/normalize.py). */
export type PathOrder = 'root_first' | 'leaf_first'

/** Which sign a column's numbers use as the decimal one (backend orchestration/number_format.py). */
export type NumberFormat = 'decimal_comma' | 'decimal_point'

export interface MappingColumnSpec {
  field: string
  /** One unit for all rows; for bare numbers. */
  unit?: string
  /** The column that holds each row's unit, instead of `unit`. It feeds no field of its own. */
  unit_column?: string
  level?: number
  /** Said only when the paths are written leaf first ("Shampoo > Hair care"); absent is root first. */
  path_order?: PathOrder
  /** How the column's numbers that read either way ("1.000") are read. */
  number_format?: NumberFormat
  /** The upload the person chose the number format for: only such an answer may go against the cells. */
  number_format_upload?: string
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
  { id: 'area', label: 'Area: content in m²', kind: 'area' },
  { id: 'length', label: 'Length: content in m', kind: 'length' },
  { id: 'count', label: 'Count of pieces, wash loads', kind: 'count' },
  { id: 'content', label: 'Content, mixed units', kind: 'content' },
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

/** The columns of a supplier value (backend orchestration/normalize.py SUPPLIER): kept in their own store for the
 *  scoring, never in the product's fields or a briefing, never a key, and never shown to a model — the AI mapping
 *  proposal gets these columns without their values. */
export const SUPPLIER_FIELDS = [
  { id: 'supplier_value', label: 'Supplier value' },
  { id: 'supplier_unit', label: 'Supplier value: unit' },
  { id: 'supplier_per', label: 'Supplier value: per piece, kg, l, m² or m' },
  { id: 'supplier_source', label: 'Supplier value: source' },
  { id: 'supplier_boundary', label: 'Supplier value: boundary' }
] as const

export type SupplierFieldId = (typeof SUPPLIER_FIELDS)[number]['id']

export const isSupplierField = (field: string): boolean => SUPPLIER_FIELDS.some((f) => f.id === field)

/** The columns no model ever sees (backend orchestration/normalize.py SALES and PRIVATE): sales figures, used only by
 *  the program for choosing pilots and the review sample, and any column a person marks private. Kept in a store of
 *  their own, never a key, and left out of the AI mapping proposal altogether. */
export const SALES_FIELDS = [
  { id: 'sales_revenue', label: 'Sales revenue' },
  { id: 'units_sold', label: 'Units sold' }
] as const
export const PRIVATE_FIELD = 'private'

export const isSalesField = (field: string): boolean => SALES_FIELDS.some((f) => f.id === field)
export const isConfidentialField = (field: string): boolean => field === PRIVATE_FIELD || isSalesField(field)

/** The address of a product's photo (backend orchestration/normalize.py PHOTO): no product data and never a key. */
export const PHOTO_FIELD = 'photo_url'

/** Besides a field, a column can be kept as a free extra field or left out. */
export const EXTRA_FIELD = 'extra'
export const IGNORE_FIELD = 'ignore'

export const MASS_UNITS = ['mg', 'g', 'kg', 't', 'lb', 'oz'] as const
export const VOLUME_UNITS = ['ml', 'cl', 'dl', 'l', 'm3'] as const
/** The area and length units a column can name; the backend also reads them as m2, qm, meter and the like. */
export const AREA_UNITS = ['mm²', 'cm²', 'm²'] as const
export const LENGTH_UNITS = ['mm', 'cm', 'm', 'km'] as const

/** A unit or basis as units are compared: without case, except a capital M alone — months, never a metre. The
 *  backend compares the same way (orchestration/normalize.py CASED_UNITS). */
export function unitKey(unit: string): string {
  const u = unit.trim()
  return u === 'M' ? u : u.toLowerCase()
}
export const MAX_CATEGORY_LEVELS = 6

// -- work orders --------------------------------------------------------------------------------------------

/** A proposed filter: the text for the editor, or why the description cannot be one. */
export type FilterSuggestion =
  | { filter: string; count?: number; note?: string }
  | { none: string }
  | { error: string }

/** A proposed plan: the steps for the form, or why the change needs the AI worker in words. */
export type PlanSuggestion =
  | { plan: Record<string, unknown>; note?: string }
  | { none: string }
  | { error: string }

/** A model of a saved version to be opened as a model of its own. `birth`: one id per wish, so asking again finds the
 *  copy that was made. */
export interface CopyRequest {
  versionId: string
  productId: string
  name: string
  birth: string
}

export type OpenedCopy = { database: string } | { error: string }

/** What putting a backup back came to: the binding's state after it, or why it did not happen. */
export type RestoreOutcome = { bindingState: string } | { error: string }
