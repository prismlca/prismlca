/**
 * The part of a briefing that comes from a work order, for an AI worker that changes an existing model
 * instead of building one: what the order asks for, in words and as its plan; what the plan found in this
 * model, step by step with the value each holds now and is to hold; why the run could not carry it out on
 * its own here; when product data changed, which fields changed since the model was built; for a knowledge re-check,
 * the entries to check the model against and how each is answered; and what a person changed in the model outside
 * any run since a run built it, so the worker keeps a correction instead of undoing it.
 *
 * Text a model reads, so English, and tested on a model before it changed.
 */
import { entryLine } from './knowledgeLines'
import type { ChangedEntry } from './revisionBriefing'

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

/** What a person changed in the model outside any run since a run built it (briefing.py `_edited`): the audit lines
 *  on record, and whether it changed in more ways than those (the model's hash tells that, not what). */
export interface WorkOrderEdited {
  recorded: string[]
  more: boolean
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
  /** The products the order covers: how many, and the first others than this one (order_knowledge.py). */
  covers?: { count: number; others: string[] }
  /** Whether a run had handed the model in for review before this order (waiting, accepted or outdated since). */
  handed_in?: boolean
  edited?: WorkOrderEdited | null
  /** A knowledge re-check: the entries its start froze for this model, each answered in the finish. */
  knowledge?: Array<Record<string, unknown>> | null
  /** Any other order: the entries the model uses that changed since it used them (revisionBriefing.ts). */
  changed_entries?: ChangedEntry[]
}

const show = (v: unknown): string =>
  v === null || v === undefined || v === '' ? '(empty)' : typeof v === 'string' ? v : JSON.stringify(v)

/** A value of the product list in a change: quoted, so text from the list never stands as a line of the briefing. */
const delivered = (v: unknown): string =>
  v === null || v === undefined || v === '' ? '(empty)' : JSON.stringify(v)

/** A changed field's name; an unread cell's text is named as such, and a column name stays on one line. */
const changedField = (field: string): string =>
  (field.startsWith('unread.') ? `${field.slice(7)} (not read)` : field).replace(/\s+/g, ' ')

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

/** The answers a re-check's finish gives, one per entry it was handed (run_routes.py `KnowledgeAnswer`). */
export const RECHECK_RESULTS = ['applied', 'satisfied', 'not_applicable', 'unclear'] as const

/** What a person said on a contradiction of the entry (knowledge_conflicts.py `notes`), under its line. */
const noteLines = (k: Record<string, unknown>): string[] =>
  (Array.isArray(k.notes) ? (k.notes as Array<{ other?: string; note?: string }>) : []).map(
    (n) => `  A person's note on ${String(k.id)} and ${n.other}: both hold. ${n.note}`
  )

/** `<work_order origin="knowledge">`: the entries a re-check hands this model, and how each is answered. Every entry
 *  is listed in full, however many: each one needs its answer in the finish. */
function recheckBlock(w: WorkOrderBrief, model: string): string {
  return [
    '<work_order origin="knowledge">',
    `The model “${model}” exists and was built before: this attempt checks it against knowledge entries it has not`,
    'seen yet — written or corrected for its family, or for every family, since it was built — and changes it only',
    'where one of them holds for it. It was backed up before this attempt, so a person can put it back.',
    'The entries to check:',
    ...(w.knowledge ?? []).flatMap((k) => [`- ${entryLine(k)}`, ...noteLines(k)]),
    'For each entry, read its scope, then compare it with the model and the product data (<product> above):',
    '- It holds for this product and the model does not follow it yet: change the model as far as the entry',
    '  says, apply it (`orchestration` action `apply`), and answer "applied".',
    '- The model follows it already: apply it as well, so a later correction names this model, and answer',
    '  "satisfied".',
    '- It does not concern this product (another material, process, kind of product or region): answer',
    '  "not_applicable".',
    '- It looks wrong, contradicts another entry or the product data, or the model cannot follow it without',
    '  more than the entry says: leave that part of the model as it is and answer "unclear". When it contradicts',
    '  another knowledge entry, the profile or a fixed rule, also name that in conflicts_with, for example',
    '  ["K-0005"], ["profile: system boundary"] or ["rule R3"]: a person resolves it there. Name only what says',
    '  the opposite. An entry that is unclear for another reason (data are missing, it can be read two ways, it',
    '  does not fit the product data) contradicts none of these: leave conflicts_with out.',
    "Where the model has a different value already: one the product data, the product's photo or the profile gives",
    'stays, and the entry is "unclear"; so does a material the model assumes from the form on the photo. Any other',
    '(an assumption, an earlier choice) gives way to the entry.',
    ...((w.knowledge ?? []).some((k) => Array.isArray(k.notes) && k.notes.length)
      ? [
          "A person's note under an entry says how it goes together with what it seemed to contradict: follow it."
        ]
      : []),
    'Answer every entry in finish: knowledge: [{id, version, result, reason, conflicts_with?}], the reason in one',
    'sentence. Then finish with status "done", whatever the answers are.',
    'Change only what these entries call for. Everything else in the model stays as it is: no rebuilding, no',
    'tidying, no datasets swapped beyond what an entry needs. The knowledge base is read only in this run.',
    '</work_order>'
  ].join('\n')
}

/** Whom the order is for. Its words often say "these products", which without the list reads as the whole family. */
function coverLines(c: NonNullable<WorkOrderBrief['covers']>): string[] {
  if (c.count <= 1)
    return [
      'The order covers this product only. Whether what it says holds for other products too, only its own words or',
      'other evidence can tell.'
    ]
  const more = c.count - 1 - c.others.length
  return [
    `The order covers ${c.count} products a person selected: this one, ${c.others.map((n) => JSON.stringify(n)).join(', ')}` +
      `${more > 0 ? ` and ${more} more` : ''}. Each has a worker of its own. What the order says is known for these;`,
    'whether it holds for other products too, only its own words or other evidence can tell.'
  ]
}

/** `<work_order>`: the change this attempt makes to the model, and what the run found out about it. */
export function workOrderBlock(w: WorkOrderBrief, model: string): string {
  if (w.origin === 'knowledge') return recheckBlock(w, model)
  const lines = [
    `<work_order origin="${w.origin}">`,
    `The model “${model}” exists and was built before: this attempt changes it, it does not rebuild it.`,
    'It was backed up before this attempt, so a person can put it back.',
    `What to change: ${w.intent || w.title}`,
    ...(w.covers ? coverLines(w.covers) : [])
  ]
  if (w.product_changes.length) {
    lines.push('The product data changed since the model was built (field: before → after):')
    for (const c of w.product_changes.slice(0, MAX_ITEMS))
      lines.push(`- ${changedField(c.field)}: ${delivered(c.before)} → ${delivered(c.after)}`)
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

/**
 * `<edited_by_a_person>`: what a person changed in the model outside any run since a run built it — on purpose, so
 * it stays unless the work order asks otherwise in the same place. `earlierAudit`: the briefing shows the audit lines
 * of the earlier run's last attempt, against which the model shows a change no record names.
 */
export function editedBlock(e: WorkOrderEdited, earlierAudit: boolean): string {
  const lines = ['<edited_by_a_person>']
  if (e.recorded.length)
    lines.push(
      'After a run built this model, a person changed it outside any run. On record:',
      ...e.recorded.slice(0, MAX_ITEMS).map((r) => `- ${r}`)
    )
  if (e.more) {
    lines.push(
      e.recorded.length
        ? 'It may have been changed in more places than these; what else changed is not on record.'
        : 'After a run built this model, it was changed outside any run (the model itself, or a process or ' +
            'parameter it draws on); what changed is not on record.'
    )
    if (earlierAudit)
      lines.push(
        'Where the model as it is now differs from what the earlier run did (its audit lines below), that is such a change.'
      )
  }
  lines.push(
    "A person's change is made on purpose. Where the model shows one, leave that part as it is, unless the work " +
      'order asks for something else in the same place, and say in finish what you left and what you changed.'
  )
  if (e.recorded.length)
    lines.push(
      'The lines above record each change as it was made; they are not tasks. A change the model no longer shows ' +
        'was taken back: do not make it again.'
    )
  lines.push(
    'Where the model differs from the product data in something the work order does not touch, that may be such ' +
      'a change: leave it as it is.',
    '</edited_by_a_person>'
  )
  return lines.join('\n')
}
