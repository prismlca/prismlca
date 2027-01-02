/** The words the work order panels use: verdicts, outcomes, one line per step and per plan step. */
import type { Outcome, PlanOp, Verdict, WorkOrder } from './workOrderApi'

export const VERDICT_LABEL: Record<Verdict, string> = {
  would_change: 'Would change',
  unchanged: 'Already as planned',
  no_match: 'Nothing matches',
  ambiguous: 'Needs a decision',
  not_ready: 'No model yet'
}

/** The verdict labels of one order: where the order hands its ambiguous targets to the AI worker, they wait for no
 *  decision. */
export const verdictLabels = (order: Pick<WorkOrder, 'ambiguous'>): Record<Verdict, string> =>
  order.ambiguous === 'agent' ? { ...VERDICT_LABEL, ambiguous: 'Goes to the AI worker' } : VERDICT_LABEL

export const OUTCOME_LABEL: Record<Outcome, string> = {
  changed: 'Changed',
  unchanged: 'Unchanged',
  skipped: 'Skipped',
  needs_decision: 'Needs a decision',
  failed: 'Failed',
  returned: 'Back in review'
}

/** The models a finished pre-check leaves to the AI worker once those with nothing to change are left out; 0 while one
 *  is not checked yet, or none is left. Where a person left some out already, the others are theirs to have checked. */
export function affectedModels(order: WorkOrder): number {
  const p = order.precheck
  if (!p || p.open || order.state !== 'draft') return 0
  return p.nothing + p.work - (p.left_out || p.can_leave_out)
}

const show = (v: unknown): string =>
  v === null || v === undefined || v === '' ? '(empty)' : typeof v === 'string' ? v : JSON.stringify(v)

/** A step's value as a person reads it: a dataset key, a formula, an amount or a text. */
export function valueText(kind: string, v: unknown): string {
  if (!v || typeof v !== 'object') return show(v)
  const o = v as Record<string, unknown>
  if (kind === 'replace_supplier' && Array.isArray(o.input)) return o.input.join(' / ')
  if (o.formula) return `= ${String(o.formula)}`
  if ('amount' in o) return show(o.amount)
  if ('value' in o) return show(o.value)
  return show(v)
}

/** What a step acts on. */
export function opWhere(op: PlanOp): string {
  if (op.kind === 'set_parameter') return `parameter ${op.name}`
  if (op.kind === 'set_study_field') return `study: ${op.field?.replace(/_/g, ' ')}`
  if (op.kind === 'add_tag') return `process ${op.process}`
  return `${op.label ?? op.uid ?? ''} in ${op.process ?? ''}`
}

/** One step: what it acts on, from what to what. */
export function opText(op: PlanOp): string {
  if (op.kind === 'add_tag') {
    const t = (op.after ?? {}) as { dimension?: string; value?: string }
    return `Tag ${opWhere(op)} with ${t.dimension}: ${t.value}`
  }
  const to = op.to ? ` (${op.to})` : ''
  return `${opWhere(op)}: ${valueText(op.kind, op.before)} → ${valueText(op.kind, op.after)}${to}`
}

const STEP_VERB: Record<string, string> = {
  replace_supplier: 'Replace the supplier of',
  set_amount: 'Set the amount of',
  set_parameter: 'Set the parameter',
  add_tag: 'Tag',
  set_study_field: 'Set the study field'
}

function matchText(m: Record<string, unknown> | undefined): string {
  if (!m) return ''
  const what = [
    m.name ? `“${String(m.name)}”` : '',
    m.name_contains ? `names containing “${String(m.name_contains)}”` : '',
    m.cpc ? `CPC ${String(m.cpc)}` : '',
    m.material ? `${String(m.material)} inputs` : '',
    m.input_code ? `code ${String(m.input_code)}` : ''
  ].filter(Boolean)
  const where = m.location && m.location !== '*' ? ` in ${String(m.location)}` : ''
  const scope = m.scope === 'reference' ? ' of the reference process' : m.scope === 'all' ? ' anywhere' : ''
  return `${what.join(', ')}${where}${scope}`
}

function valueOf(s: Record<string, unknown>): string {
  if (s.factor !== undefined) return `× ${String(s.factor)}`
  if (s.formula !== undefined) return `= ${String(s.formula)}`
  return `to ${show(s.amount)}`
}

/** One plan step as a sentence, for the plan's summary. */
export function stepText(s: Record<string, unknown>): string {
  const kind = String(s.kind ?? '')
  const verb = STEP_VERB[kind] ?? kind
  if (kind === 'replace_supplier') {
    const w = (s.replace_with ?? {}) as Record<string, unknown>
    const to = w.code
      ? `${String(w.database)} / ${String(w.code)}`
      : `“${String(w.name)}”${w.location === 'same' || !w.location ? ' (same location)' : w.location === '*' ? ' (any location)' : ` in ${String(w.location)}`}`
    return `${verb} ${matchText(s.match as Record<string, unknown>)} with ${to}`
  }
  if (kind === 'set_amount') return `${verb} ${matchText(s.match as Record<string, unknown>)} ${valueOf(s)}`
  if (kind === 'set_parameter') return `${verb} ${String(s.name)} ${valueOf(s)}`
  if (kind === 'add_tag')
    return `${verb} ${s.process === 'all' ? 'every process' : 'the reference process'} with ${String(s.dimension)}: ${String(s.value)}`
  if (kind === 'set_study_field')
    return `${verb} ${String(s.field).replace(/_/g, ' ')} to “${String(s.value)}”`
  return JSON.stringify(s)
}

/** A score, short. */
export const scoreText = (v: number | null | undefined): string =>
  v === null || v === undefined
    ? '—'
    : Math.abs(v) >= 1000 || Math.abs(v) < 0.01
      ? v.toExponential(2)
      : v.toPrecision(3)
