/**
 * The briefing: the user message an attempt starts with. The fixed parts come first (the profile, the
 * fixed rules with the full text of every chosen skill), so a provider's prompt cache can hold them; the
 * product's data stands in a block of its own, as material and never as instructions. A follow-up
 * attempt gets the same briefing with the model as it is now and what the previous attempt left, instead
 * of the note that the model is empty.
 *
 * Text a model reads, so English, and tested on a model before it changed.
 */
import { asSold } from './asSold'
import { auditOfTurn, graph, parameters, referenceCandidates, type Transport } from './coreCalls'
import { copiedConcernsBlock } from './copiedConcerns'
import { familyCheckBlock } from './familyCheck'
import { copyStartBlock, precedentBlock } from './precedentBriefing'
import { productBlock } from './productBriefing'
import { changedEntriesBlock, orderEntriesBlock, revisionBlock } from './revisionBriefing'
import type { Briefing, PreviousAttempt, Profile } from './runRecords'
import { entryLine } from './knowledgeLines'
import { editedBlock, workOrderBlock } from './workOrderBriefing'

/** What the scheduler read from the model just before a follow-up attempt. */
export interface ModelNow {
  processes: Array<{ code: string; name: string }>
  links: number
  backgroundLinks: number
  reference: Array<{ code: string; name: string }>
  parameters: Array<{ name: string; amount?: number | null; unit?: string | null }>
}

const MAX_LIST = 40

/** Read the model's state for `<model_now>`: its processes, links, reference candidates and parameters. */
export async function readModelNow(api: Transport, db: string): Promise<ModelNow> {
  const g = await graph(api, db)
  const refs = (await referenceCandidates(api, db)).filter((c) => c.is_root)
  const params = await parameters(api, db)
  return {
    processes: g.nodes.map((n) => ({
      code: n.code ?? (n.id ?? '').split('/').slice(1).join('/'),
      name: n.name ?? ''
    })),
    links: g.edges.length,
    backgroundLinks: (g.bg_edges ?? []).length,
    reference: refs.map((r) => ({ code: r.code, name: r.name ?? '' })),
    parameters: params.map((p) => ({ name: p.name, amount: p.amount, unit: p.unit }))
  }
}

/** The audit lines of a turn, for `<previous_attempt>`; empty when they cannot be read. */
export async function auditLines(api: Transport, turnId: string): Promise<string[]> {
  try {
    return (await auditOfTurn(api, turnId)).map((e) => e.summary ?? e.action ?? '').filter(Boolean)
  } catch {
    return []
  }
}

const list = (items: unknown[] | undefined): string =>
  items && items.length
    ? items.map((m) => (Array.isArray(m) ? m.join(' › ') : String(m))).join('; ')
    : '(none)'

/** The sources the profile allows; a profile from before the setting allows what a new one does. */
export const allowedSources = (p: Profile): string[] =>
  p.allowed_sources ?? ['product data', 'knowledge base', 'background database']

/** System boundaries that end at the factory gate, so the product never travels to the shop inside them. */
const BOUNDARIES_WITHOUT_DISTRIBUTION = new Set(['cradle-to-gate', 'gate-to-gate'])

function profileBlock(rev: number, p: Profile): string {
  const fu = p.functional_unit ?? {}
  const td = p.transport_defaults ?? {}
  return [
    `<profile rev="${rev}">`,
    `Method settings (binding): Purpose: ${p.purpose || '(not stated)'}. Background: ${p.background?.database || '(not set)'}. ` +
      `Methods: ${list(p.methods)}.`,
    `Functional unit: ${fu.primary || '(not set)'}${fu.secondary ? ` (also report ${fu.secondary})` : ''}. ` +
      `${[asSold(fu.primary), `System boundary: ${p.boundary || '(not set)'}.`].filter(Boolean).join(' ')}`,
    `Life-cycle stages, tag them with these values only: ${list(p.stages)}.`,
    `Electricity: ${p.electricity || '(not set)'}. Country of sale: ${p.country_of_sale || '(not set)'}. ` +
      `Web research: ${p.web_research ? 'on' : 'off'}.`,
    `Allowed sources, use no other: ${list(allowedSources(p))}.`,
    // A boundary that ends at the factory gate leaves distribution out; the distance kept in the profile
    // would otherwise read as an order to model it.
    BOUNDARIES_WITHOUT_DISTRIBUTION.has(p.boundary ?? '')
      ? `Distribution: outside the system boundary (${p.boundary}); do not model it.`
      : `Defaults (only where the product data says nothing): distribution ${td.distribution_km ?? '?'} km by ${td.mode || '(not set)'}.`,
    '</profile>'
  ].join('\n')
}

function rulesBlock(r: Briefing['rules']): string {
  const own = r.rules.map((x) => (typeof x === 'string' ? x : `${x.id ? `${x.id}: ` : ''}${x.text ?? ''}`))
  const skills = r.skills.map((s) => `<skill id="${s.id}" name="${s.name}">\n${s.content.trim()}\n</skill>`)
  return [
    `<fixed_rules rev="${r.rev}">`,
    'These are binding. You cannot change them, and a knowledge entry never overrides them.',
    ...(own.length || skills.length ? [...own, ...skills] : ['(no fixed rules beyond the profile)']),
    '</fixed_rules>'
  ].join('\n')
}

function familyBlock(b: Briefing): string {
  const path = b.family.path.length ? b.family.path.join(' › ') : '(no family)'
  // The family's playbook, written by a person at the pilots' release, is read first.
  const playbook = b.knowledge.filter((k) => k.topic === 'Playbook')
  const entries = [...playbook, ...b.knowledge.filter((k) => k.topic !== 'Playbook')].map((k) =>
    entryLine(k, k.topic === 'Playbook' ? 'Playbook of this family, read it first' : undefined)
  )
  const knowledge = !allowedSources(b.profile.body).includes('knowledge base')
    ? ['The knowledge base is not an allowed source for this portfolio.']
    : entries.length
      ? entries
      : ['No knowledge entries for this family yet.']
  // By topic only: not read, so a write still shows them first (knowledgeShown.ts).
  const more = entries.length ? (b.knowledge_more ?? []) : []
  const rest = more.length
    ? [
        `${more.length} more may concern this product and are not shown; knowledge_search their topic when it comes up:`,
        ...more.slice(0, MAX_LIST).map((k) => `- ${k.id} ${k.topic}`),
        ...(more.length > MAX_LIST ? [`- … and ${more.length - MAX_LIST} more`] : [])
      ]
    : []
  return [`<family path="${path}">`, ...knowledge, ...rest, '</family>'].join('\n')
}

function modelNowBlock(name: string, m: ModelNow): string {
  const procs = m.processes.slice(0, MAX_LIST).map((p) => `${p.name} (${p.code})`)
  const params = m.parameters
    .slice(0, MAX_LIST)
    .map((p) => `${p.name} = ${p.amount ?? '?'}${p.unit ? ` ${p.unit}` : ''}`)
  return [
    '<model_now>',
    `Read from the model “${name}” just before this attempt: ${m.processes.length} process(es), ${m.links} link(s) ` +
      `between them, ${m.backgroundLinks} input(s) from outside the model, ${m.parameters.length} parameter(s).`,
    `Processes: ${procs.join('; ') || '(none)'}${m.processes.length > MAX_LIST ? '; …' : ''}`,
    `Used by no other process (the reference candidates): ${m.reference.map((r) => `${r.name} (${r.code})`).join('; ') || '(none)'}`,
    `Parameters: ${params.join('; ') || '(none)'}${m.parameters.length > MAX_LIST ? '; …' : ''}`,
    '</model_now>'
  ].join('\n')
}

/** A run that takes up an outdated model: why it is outdated, and that a person may have changed it since. */
function outdatedBlock(reason: string): string {
  return [
    '<outdated>',
    'An earlier run built this model and handed it in for review; a person may have accepted it since. ' +
      `It is outdated now. The first reason recorded: ${reason}`,
    'Bring it up to date with the profile, the fixed rules and the product data above, and keep what still ' +
      'holds; do not build it again from the start.',
    'Where the model as it is now differs from what the earlier run did (its audit lines below), a person ' +
      'changed it after that run, on purpose: keep the change unless the profile, the fixed rules or the ' +
      'product data now say otherwise, and say in finish what you kept and what you changed.',
    '</outdated>'
  ].join('\n')
}

/** What an earlier run's attempt is to this one: the run that built the outdated model it takes up, one that worked
 *  on a model handed in for review since (built it, or maintained it), or one that left it unfinished. */
const EARLIER = {
  built: 'This is the last attempt of the earlier run that built this model.',
  worked: 'This is the last attempt of an earlier run on this model.',
  unfinished: 'An earlier run worked on this model and did not complete it; this is its last attempt.'
}

function previousBlock(prev: PreviousAttempt, audit: string[], earlier: keyof typeof EARLIER): string {
  const f = prev.finish as { summary?: string; open_points?: string[]; concerns?: string[] } | null
  const lines = [`<previous_attempt n="${prev.n}"${prev.inherited ? ' run="earlier"' : ''}>`]
  if (prev.inherited) lines.push(EARLIER[earlier])
  lines.push(
    prev.finish_status
      ? `It finished with status "${prev.finish_status}": ${f?.summary ?? ''}` +
          (f?.open_points?.length ? ` Open points: ${f.open_points.join('; ')}.` : '')
      : `It ended without finish (${prev.outcome ?? prev.state}).`
  )
  // Your finish replaces this one for the person who reviews the model, its concerns included.
  if (f?.concerns?.length)
    lines.push(
      'Concerns it gave the person who decides on this model. In your finish, name again each that still holds:',
      ...f.concerns.map((c) => `- ${c}`)
    )
  if (prev.gate_report && !prev.gate_report.passed) {
    lines.push('The run checked the model and it did not pass:')
    for (const g of prev.gate_report.gates.filter((x) => !x.ok)) lines.push(`- ${g.gate}: ${g.detail}`)
  }
  if (audit.length) {
    lines.push('What it changed in the model (the audit lines of its turn; they may be incomplete):')
    for (const a of audit.slice(-60)) lines.push(`- ${a}`)
  }
  for (const a of prev.answers) lines.push(`Answer to ${a.id} (“${a.question}”): ${a.answer ?? ''}`)
  for (const o of prev.open ?? [])
    lines.push(
      `Still waiting for a person: ${o.id} (“${o.question}”). Build everything that does not depend on it, ` +
        'then finish with status "waiting".'
    )
  lines.push(
    "Read the model's current state before you continue; do not redo what is already there. " +
      'Where the audit lines and the model disagree, the model is right.'
  )
  lines.push('</previous_attempt>')
  return lines.join('\n')
}

export interface BriefingExtras {
  /** The model's name now. */
  model: string
  /** What this attempt may spend, in USD. */
  capUsd: number
  /** The model as it is now, for a follow-up attempt; absent for the first. */
  modelNow?: ModelNow
  /** The previous attempt's audit lines. */
  audit?: string[]
  /** How the precedent of a model built new is built (its brief), when it has one. */
  precedentBrief?: string
}

/** One sentence on the product's place in its family's wave. */
function roleLine(b: Briefing): string[] {
  if (b.role === 'follower')
    return b.start?.precedent
      ? [
          'Earlier models of its family were released or accepted by a person: what they settled is in <family> below.'
        ]
      : []
  if (b.role === 'pilot' && b.family.key)
    return [
      "It is a pilot of its family: the family's other products are built after a person has looked at it,",
      allowedSources(b.profile.body).includes('knowledge base')
        ? 'from what it settles. Write what they will need into the knowledge base (knowledge_write).'
        : 'from what it settles.'
    ]
  return []
}

function startBlocks(b: Briefing, x: BriefingExtras): string[] {
  const prev = b.previous_attempt
  const r = b.revision
  const doubted = copiedConcernsBlock(b.copied_concerns)
  const concerns = doubted.length ? ['', ...doubted] : []
  if (x.modelNow && (prev || b.outdated || r))
    return [
      modelNowBlock(x.model, x.modelNow),
      ...(b.outdated ? ['', outdatedBlock(b.outdated)] : []),
      ...(r ? ['', revisionBlock(r, allowedSources(b.profile.body).includes('knowledge base'))] : []),
      ...(r?.entries.length ? ['', changedEntriesBlock(r.entries)] : []),
      ...(prev ? ['', previousBlock(prev, x.audit ?? [], b.outdated ? 'built' : 'unfinished')] : []),
      ...concerns
    ]
  if (b.start?.strategy === 'copy' && b.start.precedent)
    return [copyStartBlock(x.model, b.start), ...concerns]
  const empty = [
    '<start>',
    `The model “${x.model}” is empty except for its study, which the run filled in from the profile.`,
    '</start>'
  ]
  return b.start?.precedent && x.precedentBrief
    ? [...empty, '', precedentBlock(b.start, x.precedentBrief)]
    : empty
}

/** For a work order: the model as it is, the order, what a person changed in it, and what an earlier attempt left. */
function workOrderBlocks(b: Briefing, x: BriefingExtras): string[] {
  const prev = b.previous_attempt
  const w = b.work_order!
  return [
    ...(x.modelNow ? [modelNowBlock(x.model, x.modelNow), ''] : []),
    workOrderBlock(w, x.model),
    ...(w.changed_entries?.length && allowedSources(b.profile.body).includes('knowledge base')
      ? ['', orderEntriesBlock(w.changed_entries)]
      : []),
    ...(w.edited ? ['', editedBlock(w.edited, !!prev?.inherited && !!x.audit?.length)] : []),
    ...(prev ? ['', previousBlock(prev, x.audit ?? [], w.handed_in ? 'worked' : 'unfinished')] : [])
  ]
}

/**
 * The order the review gate makes cheapest. The gate takes only a review that saw the final model, text
 * included, so an edit after a review costs another one — and many of those edits are only text: a limitation
 * or a comment written to answer a finding. Such an answer belongs in the finding's outcome, which the report
 * prints, and an outcome recorded before the next review is one that review reads: it checks what was recorded
 * as fixed, and raises a rejected point again only with new evidence (reviewHistory.ts). The gate stays as it
 * is: the review vouches for the text the acceptance shows.
 */
const REVIEW_ORDER = [
  "So every edit after a review needs another review. Write all of the model's text — comments, assumptions,",
  'goal, limitations — before the first one. After a review, change the model where a finding calls for it',
  '(a figure, a dataset, a scenario, a sentence that is wrong or stale). A finding you reject or leave open is',
  'answered by its "reason" — the report prints open findings with it under Limitations — not by a new comment',
  'or limitation. Record the outcomes before you review again: the next review reads them.'
]

export function briefingText(b: Briefing, x: BriefingExtras): string {
  const intro = b.work_order
    ? `You are changing the existing life-cycle model of ONE product for a work order: ${b.work_order.title}.`
    : b.revision
      ? `You are revising the life-cycle model of ONE product you built in an orchestrated batch: ${b.run.title}.`
      : `You are building the life-cycle model of ONE product as part of an orchestrated batch: ${b.run.title}.`
  return [
    intro,
    `This model is yours (“${x.model}”); nobody is watching this run, and nobody can answer a question before it ends.`,
    ...roleLine(b),
    '',
    profileBlock(b.profile.rev, b.profile.body),
    '',
    rulesBlock(b.rules),
    '',
    ...productBlock(b.product),
    '',
    familyBlock(b),
    '',
    ...(b.family_check ? [...familyCheckBlock(b.family_check), ''] : []),
    ...(b.work_order ? workOrderBlocks(b, x) : startBlocks(b, x)),
    '',
    '<done_when>',
    'The run checks this itself after you finish: one reference process with the functional unit above;',
    b.work_order
      ? 'all methods calculate; the health check shows no errors; every assumption you made is written into the'
      : 'all methods calculate; the health check shows no errors; the study matches the profile; every assumption',
    b.work_order
      ? 'model; review_model reviewed the final state (with the reference process and a method)'
      : 'is written into the model; review_model reviewed the final state (with the reference process and a method)',
    'after your last edit — comments, goal and limitations count as edits, and a call with "resolutions" only',
    'records — and each of its findings has an outcome on record. Then call orchestration with action "finish".',
    ...REVIEW_ORDER,
    `Budget for this product: $${x.capUsd.toFixed(2)}.`,
    '</done_when>'
  ].join('\n')
}
