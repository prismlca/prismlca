/**
 * Work orders as the orchestration page reads and writes them: the draft, the preview of its filter, the dry
 * run with each target's verdict and steps, a person's answer for an ambiguous target, and what each target
 * came to. Starting a run, putting a backup back and the proposals go through the main process
 * (`window.prism.orchestration`), because the run works there and a restore writes to the core.
 */
import type { PrecheckResult } from '../../../../shared/orchestration'
import { api } from '../../lib/api'

const R = '/api/v1/orchestration'
const enc = encodeURIComponent

export type Verdict = 'would_change' | 'unchanged' | 'no_match' | 'ambiguous' | 'not_ready'
/** What became of a target: a work order's outcomes, and `returned` for a model given back to review without a
 *  run (returning.py). */
export type Outcome = 'changed' | 'unchanged' | 'skipped' | 'needs_decision' | 'failed' | 'returned'

export interface PlanOp {
  seq: number
  step: number
  kind: string
  before: unknown
  after: unknown
  process?: string
  uid?: string
  label?: string | null
  to?: string | null
  name?: string
  field?: string
}

export interface TargetOption {
  database: string
  code: string
  name?: string | null
  location?: string | null
  unit?: string | null
}

export interface WorkTarget {
  product_id: string
  product_name: string | null
  binding_id: string | null
  model: string | null
  verdict: Verdict
  ops: PlanOp[]
  detail: Array<{
    step?: number
    note?: string
    not_found?: string[]
    unknown?: number
    left_alone?: number
  }> | null
  question: {
    why?: string
    inputs: Array<{ step: number; process?: string; uid?: string; label?: string | null; why: string }>
    options: TargetOption[]
  } | null
  /** `precheck`: a person left the target out because the pre-check found nothing to change (`leaveOut`). */
  choice: { kind: 'option' | 'agent' | 'skip' | 'precheck'; database?: string; code?: string } | null
  run_id: string | null
  task: {
    id: string
    state: string
    strategy: string | null
    outcome: Outcome | null
    note: string | null
    report: { lead?: { method: string[] | null; before: number | null; after: number | null } } | null
  } | null
  backup: { id: string; restored_at: string | null; freed_at?: string | null } | null
  /** A knowledge re-check: the entries open for the model (dry run) or handed to its worker (started). */
  entries?: RecheckEntry[] | null
  /** A knowledge re-check: what a pre-check said of these entries, as long as it holds for the model as it is. */
  precheck?: PrecheckVerdict[] | null
  /** A knowledge re-check: what its worker answered for each entry, from its last finish. */
  answers?: RecheckAnswer[] | null
}

export interface PrecheckVerdict {
  id: string
  version: number
  result: PrecheckResult
  reason: string | null
  /** The language model that answered. */
  model: string
}
export interface RecheckEntry {
  id: string
  version: number
  topic?: string | null
  statement?: string | null
}

export interface RecheckAnswer {
  id: string
  version: number
  result: 'applied' | 'satisfied' | 'not_applicable' | 'unclear'
  reason?: string
  /** With `unclear`: what the entry contradicts, as the knowledge base marks it. */
  conflicts_with?: string[]
}

export interface OrderKnowledgeChange {
  id: string
  version: number
  corrected: boolean
  topic: string | null
  /** Why the entry was wrong; null for a new one. */
  reason: string | null
  /** How many models of products outside the order used the entry when it was corrected. */
  outside: number
  /** The entry still reads as the order's worker left it. */
  current: boolean
}

export interface WorkOrder {
  id: string
  portfolio_id: string
  title: string
  origin: 'user' | 'resync' | 'knowledge'
  state: 'draft' | 'started' | 'cancelled'
  selection: string
  intent: string
  plan: { steps: Array<Record<string, unknown>>; exceptions?: string[] } | null
  ambiguous: 'decide' | 'agent'
  dry_run: { at?: string; counts?: Partial<Record<Verdict, number>>; unknown?: number; no?: number }
  dry_run_current: boolean
  run_id: string | null
  runs: Array<{ id: string; state: string; created_at: string }>
  /** The first page of targets; `WorkTargets` reads the others with `targets()`. */
  targets: WorkTarget[]
  targets_total: number
  /** Targets answered since the last run left them waiting for a decision: what a follow-up run takes. */
  answered_waiting: number
  /** For a draft "Product data updated": how many of the products to update have a new name or category since
   *  their family was set. */
  family_behind?: number
  /** The knowledge entries the order's workers wrote or corrected, in the order they did. */
  knowledge_changes?: OrderKnowledgeChange[]
  /** For a knowledge re-check: how many targets a pre-check found nothing to change in, how many it did or could not
   *  tell, how many have an entry without a verdict, how many a person left out on its word and how many more could
   *  be (not one with newer product data waiting), and what its requests cost. */
  precheck?: {
    nothing: number
    work: number
    open: number
    left_out: number
    can_leave_out: number
    spent_usd: number
  } | null
  counts: { verdict: Partial<Record<Verdict, number>>; outcome: Partial<Record<Outcome, number>> }
}

export interface WorkOrderRow {
  id: string
  title: string
  origin: WorkOrder['origin']
  state: WorkOrder['state']
  run_id: string | null
  run_state: string | null
  targets: number
  created_at: string
}

/** A new work order asked for from elsewhere on the page: what it selects, and what it is for. */
export type WorkOrderSeed = Required<Pick<Draft, 'title' | 'selection' | 'intent'>>

/** A text as a string of the filter language: double quotes, with quote and backslash escaped. */
export const filterString = (text: string): string => `"${text.replace(/[\\"]/g, (c) => `\\${c}`)}"`

export interface SelectionPreview {
  counts: { match: number; no: number; unknown: number }
  matches: Array<{ id: string; name: string | null; family: string | null; model: string | null }>
  unknown: Array<{ id: string; label: string | null; reasons: string[] }>
  /** What bringing the models' index up to date did; `unchecked` models were left for the next preview. */
  index?: {
    fresh: number
    reindexed: number
    unchecked: number
    failed: Array<{ model: string; reason: string }>
  }
}

export interface Draft {
  title?: string
  selection?: string
  intent?: string
  plan?: WorkOrder['plan']
  /** Take the plan away: every target then goes to the AI worker with the change in words. */
  clear_plan?: boolean
  ambiguous?: WorkOrder['ambiguous']
}

export const workOrderApi = {
  list: (portfolioId: string) =>
    api<WorkOrderRow[]>('GET', `${R}/portfolios/${enc(portfolioId)}/work-orders`),
  get: (id: string) => api<WorkOrder>('GET', `${R}/work-orders/${enc(id)}`),
  targets: (
    id: string,
    q: {
      verdict?: Verdict
      outcome?: Outcome
      precheck?: 'nothing' | 'work'
      q?: string
      offset: number
      limit: number
    }
  ) => {
    const params = new URLSearchParams()
    for (const [k, v] of Object.entries(q)) if (v !== undefined && v !== '') params.set(k, String(v))
    return api<{ targets: WorkTarget[]; total: number; offset: number; limit: number }>(
      'GET',
      `${R}/work-orders/${enc(id)}/targets?${params}`
    )
  },
  create: (portfolioId: string, draft: Draft) =>
    api<WorkOrder>('POST', `${R}/portfolios/${enc(portfolioId)}/work-orders`, draft),
  /** The draft that checks models against knowledge they have not seen: the one that waits, or a new one. */
  knowledgeDraft: (portfolioId: string) =>
    api<WorkOrder>('POST', `${R}/portfolios/${enc(portfolioId)}/work-orders/knowledge`),
  update: (id: string, draft: Draft) => api<WorkOrder>('POST', `${R}/work-orders/${enc(id)}`, draft),
  cancel: (id: string) => api<WorkOrder>('POST', `${R}/work-orders/${enc(id)}/cancel`),
  dryRun: (id: string) => api<WorkOrder>('POST', `${R}/work-orders/${enc(id)}/dry-run`),
  /** Leave the targets the pre-check found nothing to change in out of the check, or take that back; with a product,
   *  only its target. */
  leaveOut: (id: string, out: boolean, productId?: string) =>
    api<WorkOrder>('POST', `${R}/work-orders/${enc(id)}/precheck/leave-out`, {
      out,
      product_id: productId ?? null
    }),
  answer: (id: string, productId: string, choice: NonNullable<WorkTarget['choice']>) =>
    api<WorkOrder>('POST', `${R}/work-orders/${enc(id)}/targets/${enc(productId)}/answer`, choice),
  preview: (portfolioId: string, text: string) =>
    api<SelectionPreview>('GET', `${R}/portfolios/${enc(portfolioId)}/selection?text=${enc(text)}`),
  checkPlan: (plan: unknown) => api<{ plan: WorkOrder['plan'] }>('POST', `${R}/plan/check`, { plan })
}
