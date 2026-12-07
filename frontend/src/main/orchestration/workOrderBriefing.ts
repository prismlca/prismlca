/**
 * The part of a briefing that comes from a work order, for an AI worker that changes an existing model
 * instead of building one: what the order asks for, in words and as its plan; what the plan found in this
 * model, step by step with the value each holds now and is to hold; why the run could not carry it out on
 * its own here; and, when product data changed, which fields changed since the model was built.
 *
 * Text a model reads, so English, and tested on a model before it changed.
 */

const MAX_ITEMS = 30

export interface WorkOrderOption {
  database: string
  code: string
  name?: string | null
  location?: string | null
  unit?: string | null
}

export interface WorkOrderOp {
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

/** What the backend tells an AI worker about its target's work order (briefing.py `work_order_of`). */
export interface WorkOrderBrief {
  title: string
  intent: string
  origin: 'user' | 'resync' | 'knowledge'
  plan: { steps: Array<Record<string, unknown>>; exceptions?: string[] } | null
  question: {
    why?: string
    inputs: Array<{ step: number; process?: string; uid?: string; label?: string | null; why: string }>
    options: WorkOrderOption[]
  } | null
  found: Array<{
    step?: number
    note?: string
    not_found?: string[]
    unknown?: number
    left_alone?: number
  }> | null
  ops: WorkOrderOp[]
  product_changes: Array<{ field: string; before: unknown; after: unknown }>
}

const show = (v: unknown): string =>
  v === null || v === undefined || v === '' ? '(empty)' : typeof v === 'string' ? v : JSON.stringify(v)

const where = (o: { process?: string; uid?: string; label?: string | null }): string =>
  [o.label ? `“${o.label}”` : '', o.process ? `in ${o.process}${o.uid ? `/${o.uid}` : ''}` : '']
    .filter(Boolean)
    .join(' ')

function value(kind: string, v: unknown): string {
  if (!v || typeof v !== 'object') return show(v)
  const o = v as Record<string, unknown>
  if (kind === 'replace_supplier' && Array.isArray(o.input)) return o.input.join('/')
  if ('formula' in o && o.formula) return `formula ${String(o.formula)}`
  if ('amount' in o) return show(o.amount)
  if ('value' in o && kind !== 'add_tag') return show(o.value)
  return show(v)
}

function opLine(o: WorkOrderOp): string {
  const at =
    o.kind === 'set_parameter'
      ? `parameter ${o.name}`
      : o.kind === 'set_study_field'
        ? `study field ${o.field}`
        : o.kind === 'add_tag'
          ? `process ${o.process ?? ''}`
          : where(o)
  if (o.kind === 'add_tag') {
    const t = (o.after ?? {}) as { dimension?: string; value?: string }
    return `- step ${o.step + 1}, add the tag ${t.dimension}: ${t.value} to ${at}`
  }
  const to = o.to ? ` (${o.to})` : ''
  return `- step ${o.step + 1}, ${o.kind} on ${at}: ${value(o.kind, o.before)} → ${value(o.kind, o.after)}${to}`
}

function questionLines(q: NonNullable<WorkOrderBrief['question']>): string[] {
  const lines = q.inputs.length
    ? [
        'Why the run could not carry the plan out on its own here:',
        ...q.inputs.slice(0, MAX_ITEMS).map((i) => `- step ${i.step + 1}, ${where(i)}: ${i.why}`)
      ]
    : q.why
      ? [q.why]
      : []
  if (q.options.length)
    lines.push(
      'Candidates the run found (none chosen): ' +
        q.options
          .slice(0, MAX_ITEMS)
          .map(
            (c) =>
              `${c.name ?? c.code} (${c.location ?? '?'}${c.unit ? `, ${c.unit}` : ''}) ${c.database}/${c.code}`
          )
          .join('; ') +
        '. Read them, choose what fits this product, and say in finish which one and why.'
    )
  return lines
}

/** `<work_order>`: the change this attempt makes to the model, and what the run found out about it. */
export function workOrderBlock(w: WorkOrderBrief, model: string): string {
  const lines = [
    `<work_order origin="${w.origin}">`,
    `The model “${model}” exists and was built before: this attempt changes it, it does not rebuild it.`,
    'It was backed up before this attempt, so a person can put it back.',
    `What to change: ${w.intent || w.title}`
  ]
  if (w.product_changes.length) {
    lines.push('The product data changed since the model was built (field: before → after):')
    for (const c of w.product_changes.slice(0, MAX_ITEMS))
      lines.push(`- ${c.field}: ${show(c.before)} → ${show(c.after)}`)
    lines.push(
      'Bring the model in line with the data as it is now (<product> above); what the change does not touch stays.'
    )
  }
  if (w.plan?.steps.length) lines.push(`The work order's plan, as written: ${JSON.stringify(w.plan)}`)
  if (w.ops.length) {
    lines.push('What the plan found in this model (what each holds now → what it is to hold):')
    lines.push(...w.ops.slice(0, MAX_ITEMS).map(opLine))
  }
  if (w.question) lines.push(...questionLines(w.question))
  for (const f of w.found ?? []) {
    if (f.note) lines.push(`Note: ${f.note}.`)
    for (const n of f.not_found ?? []) lines.push(`Step ${(f.step ?? 0) + 1} found nothing to act on: ${n}.`)
  }
  lines.push(
    'Change only what the work order asks for. Everything else in the model stays as it is: no rebuilding,',
    'no tidying, no datasets swapped beyond what the change needs. If the change cannot be made as asked,',
    'leave the model as it is and finish with status "deferred", saying why.',
    '</work_order>'
  )
  return lines.join('\n')
}
