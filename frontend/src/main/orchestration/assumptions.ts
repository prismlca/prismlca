/**
 * An assumption in the model: the marked block `[A-xxxxxx] …` that `assume` writes into the comment of an
 * exchange or process, or into a parameter's description — and the check that every recorded assumption
 * is still there.
 *
 * Two steps that cannot share a transaction: the record (backend, pending, with a stable id per attempt,
 * target and statement), then the block, written through the command bus like any edit of the model, so it
 * is audited and undoable. A repeated call finds the same record and rewrites the same block. A comment is
 * replaced whole by the bus, so the block is merged into what is there: text that is not the block stays.
 *
 * The gate reads the model, not the record's flag: a block someone deleted, or a target that is gone,
 * fails it; so does a marker no record explains.
 *
 * A model copied from a precedent comes with the original's blocks, recorded as inherited (precedents.py).
 * Each is the follower's to check: `assume` with `adapts` records it again for this product (the new block
 * replaces the old line), with `drop` it goes as not applying. The gate fails while an inherited marker
 * still stands in the model.
 */
import type { ToolCtx } from '../ai/tools'
import {
  graph,
  parameters,
  process,
  setExchangeComment,
  setParameterDescription,
  setProcessComment,
  type Transport
} from './coreCalls'
import { knowledge } from './consistencyRecords'
import { attempts, tasks, type Assumption, type AssumptionTarget } from './runRecords'
import type { ToolDeps } from './tool'

const MARKER = /\[(A-[0-9a-f]{6})\]/g
const oneLine = (s: unknown): string => (typeof s === 'string' ? s.replace(/\s+/g, ' ').trim() : '')

/** The block for one assumption: one line, starting with its marker. */
export function assumptionBlock(
  id: string,
  a: { statement: string; value?: number | null; unit?: string; basis?: string; knowledge_id?: string }
): string {
  const parts = [`[${id}] ${oneLine(a.statement)}`]
  if (typeof a.value === 'number' && Number.isFinite(a.value))
    parts.push(`Value: ${a.value}${a.unit ? ` ${oneLine(a.unit)}` : ''}.`)
  if (a.basis) parts.push(`Basis: ${oneLine(a.basis)}.`)
  if (a.knowledge_id) parts.push(`Knowledge: ${oneLine(a.knowledge_id)}.`)
  return parts.join(' ')
}

/** `existing` with the block in it: the line carrying the same marker is replaced, otherwise the block is
 *  appended on a line of its own. Every other line stays as it was. */
export function mergeBlock(existing: string, id: string, block: string): string {
  const lines = existing ? existing.split('\n') : []
  const at = lines.findIndex((l) => l.trimStart().startsWith(`[${id}]`))
  if (at >= 0) {
    lines[at] = block
    return lines.join('\n')
  }
  const kept = existing.replace(/\s+$/, '')
  return kept ? `${kept}\n${block}` : block
}

export const markersIn = (text: string): string[] => [...text.matchAll(MARKER)].map((m) => m[1])

/** `text` without the line(s) that carry `marker`'s block; every other line stays. */
export function stripMarker(text: string, marker: string): string {
  return text
    .split('\n')
    .filter((l) => !l.trimStart().startsWith(`[${marker}]`))
    .join('\n')
    .replace(/\s+$/, '')
}

const sameTarget = (a: AssumptionTarget, b: AssumptionTarget): boolean =>
  JSON.stringify({ ...a, database: '' }) === JSON.stringify({ ...b, database: '' })

/** The tool's own transport for model writes: the turn's (its headers carry the reservation, the turn
 *  id and the chat's model fence), shaped like the worker's. */
const turnTransport =
  (ctx: ToolCtx): Transport =>
  async (method, path, body) => ({ status: 200, body: await ctx.api(method, path, body) })

function cleanTarget(raw: unknown, database: string): AssumptionTarget | string {
  const t = (raw && typeof raw === 'object' ? raw : {}) as Record<string, unknown>
  const db = oneLine(t.database)
  if (!db) return "target.database is the name of this run's model."
  if (db !== database)
    return `This run builds only the model “${database}”: an assumption belongs to its own exchanges, processes or parameters.`
  if (t.kind === 'parameter') {
    const name = oneLine(t.name)
    return name ? { kind: 'parameter', database: db, name } : 'A parameter target needs its name.'
  }
  const code = oneLine(t.code)
  if (!code) return 'target.code is the code of the process (for an exchange: the process that holds it).'
  if (t.kind === 'process') return { kind: 'process', database: db, code }
  if (t.kind === 'exchange') {
    const exchange = oneLine(t.exchange)
    return exchange
      ? { kind: 'exchange', database: db, code, exchange }
      : "An exchange target needs exchange: the exchange's uid, as the process details list it."
  }
  return 'target.kind is "exchange", "process" or "parameter".'
}

/** The text the target carries now, or a sentence saying why there is none. */
async function currentText(
  api: Transport,
  t: AssumptionTarget
): Promise<{ text: string } | { missing: string }> {
  if (t.kind === 'parameter') {
    const p = (await parameters(api, t.database)).find((x) => x.name === t.name)
    return p ? { text: p.description ?? '' } : { missing: `No parameter “${t.name}” in the model.` }
  }
  let detail: Awaited<ReturnType<typeof process>>
  try {
    detail = await process(api, t.database, t.code)
  } catch {
    return { missing: `No process with the code “${t.code}” in the model.` }
  }
  if (t.kind === 'process') return { text: detail.activity.comment ?? '' }
  const ex = detail.exchanges.find((e) => e.uid === t.exchange)
  return ex
    ? { text: ex.comment ?? '' }
    : { missing: `The process “${t.code}” has no exchange with the uid “${t.exchange}”.` }
}

async function writeText(api: Transport, t: AssumptionTarget, value: string): Promise<void> {
  if (t.kind === 'parameter') await setParameterDescription(api, t.database, t.name, value)
  else if (t.kind === 'process') await setProcessComment(api, t.database, t.code, value)
  else await setExchangeComment(api, t.database, t.code, t.exchange, value)
}

const where = (t: AssumptionTarget): string =>
  t.kind === 'parameter'
    ? `the description of parameter “${t.name}”`
    : t.kind === 'process'
      ? `the comment of process “${t.code}”`
      : `the comment of exchange ${t.exchange} in process “${t.code}”`

/** Take an inherited block out of the model: the line carrying its marker goes from its target. */
async function removeInherited(
  api: Transport,
  t: AssumptionTarget,
  marker: string,
  db: string
): Promise<void> {
  const target = { ...t, database: db }
  const now = await currentText(api, target)
  if ('text' in now && markersIn(now.text).includes(marker))
    await writeText(api, target, stripMarker(now.text, marker))
}

/** `assume` with `adapts` and `drop`: an inherited assumption does not hold for this product. */
async function dropInherited(
  args: Record<string, unknown>,
  deps: ToolDeps,
  ctx: ToolCtx
): Promise<Record<string, unknown> | string> {
  const marker = oneLine(args.adapts)
  if (!marker) return 'drop needs adapts: the marker of the inherited assumption, as it stands in the model.'
  const why = oneLine(args.statement)
  if (!why) return 'drop needs a statement: why the assumption does not hold for this product.'
  const out = await knowledge.drop(deps.api, deps.attemptId, marker, why)
  await removeInherited(turnTransport(ctx), out.dropped.target, marker, ctx.activeDb ?? '')
  return { dropped: marker, removed_from: where(out.dropped.target) }
}

/** Where an assumption goes: its target, or — adapting an inherited one without a whole target — where the
 *  inherited one stands, which the worker knows only by its marker. */
async function targetOf(
  args: Record<string, unknown>,
  adapts: string | undefined,
  deps: ToolDeps,
  database: string
): Promise<AssumptionTarget | string> {
  const target = cleanTarget(args.target, database)
  if (typeof target !== 'string' || !adapts) return target
  const own = (await tasks.assumptions(deps.api, deps.taskId)).find(
    (a) => a.inherited_from && a.marker === adapts
  )
  return own ? { ...own.target, database } : target
}

/** `assume`: record the assumption, write its block into the model, mark it written. */
export async function renderAssumption(
  args: Record<string, unknown>,
  deps: ToolDeps,
  ctx: ToolCtx
): Promise<Record<string, unknown> | string> {
  if (args.drop === true) return dropInherited(args, deps, ctx)
  // The model as the turn knows it now: a rename during the turn moves it along (ToolCtx.activeDb).
  const adapts = oneLine(args.adapts) || undefined
  const target = await targetOf(args, adapts, deps, ctx.activeDb ?? '')
  if (typeof target === 'string') return target
  const statement = oneLine(args.statement)
  if (!statement) return 'assume needs the statement: what you assume, in one sentence.'
  const basis = oneLine(args.basis)
  if (!basis)
    return 'assume needs a basis: where the estimate comes from (a source, a similar product, a rule of thumb).'
  const model = turnTransport(ctx)
  const before = await currentText(model, target)
  if ('missing' in before) return `${before.missing} Record the assumption once its target exists.`
  const value = typeof args.value === 'number' ? args.value : undefined
  const extra = {
    value,
    unit: oneLine(args.unit) || undefined,
    basis,
    knowledge_id: oneLine(args.knowledge_id) || undefined
  }
  const row = await attempts.assume(deps.api, deps.attemptId, { target, statement, ...extra, adapts })
  const block = assumptionBlock(row.id, { statement, ...extra })
  // Adapting: the inherited line goes where the new block is written, or from its own target.
  const old = row.adapts
  const text = old && sameTarget(old.target, target) ? stripMarker(before.text, old.marker) : before.text
  await writeText(model, target, mergeBlock(text, row.id, block))
  if (old && !sameTarget(old.target, target))
    await removeInherited(model, old.target, old.marker, target.database)
  await attempts.rendered(deps.api, row.id)
  return { id: row.id, written_to: where(target), block, ...(old ? { replaces: old.marker } : {}) }
}

/** Every marker that stands in the model: in process and exchange comments and parameter descriptions. */
export async function modelMarkers(api: Transport, database: string): Promise<Set<string>> {
  const found = new Set<string>()
  const g = await graph(api, database)
  for (const node of g.nodes) {
    const code = node.code ?? (node.id ?? '').split('/').slice(1).join('/')
    if (!code) continue
    const detail = await process(api, database, code)
    for (const text of [detail.activity.comment ?? '', ...detail.exchanges.map((e) => e.comment ?? '')])
      for (const m of markersIn(text)) found.add(m)
  }
  for (const p of await parameters(api, database))
    for (const m of markersIn(p.description ?? '')) found.add(m)
  return found
}

/** The gate `assumptions_in_model`: every recorded assumption stands in the model at its target (one of
 *  the same statement is enough, so an assumption recorded again on a rebuilt exchange replaces the old
 *  one), every marker in the model belongs to a record of this task, and no inherited block stands in it
 *  unchecked. */
export async function checkAssumptions(
  api: Transport,
  database: string,
  all: Assumption[]
): Promise<{ ok: boolean; detail: string }> {
  const problems: string[] = []
  const rows = all.filter((r) => !r.inherited_from)
  const inherited = all.filter((r) => r.inherited_from)
  const byStatement = new Map<string, Array<{ row: Assumption; present: boolean; why?: string }>>()
  for (const row of rows) {
    const t = row.target.database === database ? row.target : { ...row.target, database }
    const now = await currentText(api, t)
    const present = 'text' in now && markersIn(now.text).includes(row.id)
    const why =
      'missing' in now ? now.missing : present ? undefined : `${where(t)} no longer carries its block.`
    const key = row.statement.toLowerCase()
    byStatement.set(key, [...(byStatement.get(key) ?? []), { row, present, why }])
  }
  for (const group of byStatement.values()) {
    if (group.some((g) => g.present)) continue
    const last = group[group.length - 1]
    problems.push(
      `${last.row.id} (“${last.row.statement}”): ${last.why} Record it again with assume on its current target.`
    )
  }
  const known = new Set([...rows.map((r) => r.id), ...inherited.map((r) => r.marker ?? r.id)])
  const found = await modelMarkers(api, database)
  const unchecked = inherited.filter((r) => found.has(r.marker ?? r.id))
  if (unchecked.length)
    problems.push(
      `${unchecked.map((r) => `[${r.marker}] (“${r.statement}”)`).join(', ')} came with the copied model and ` +
        'still stand as they were. Check each for this product: assume with adapts: "<marker>" records it ' +
        "again (the same or this product's value); with adapts and drop: true it goes, if it does not apply."
    )
  // Gone with an edit, nobody said why: each one it came with is checked, so a removal is a drop with its reason.
  const gone = inherited.filter((r) => r.state === 'pending' && !found.has(r.marker ?? r.id))
  if (gone.length)
    problems.push(
      `${gone.map((r) => `[${r.marker}] (“${r.statement}”)`).join(', ')} came with the copied model and ` +
        'are no longer in it, without a word why. For each: if it does not apply to this product, assume with ' +
        'adapts: "<marker>", drop: true and the statement saying why; if it does, assume it again with adapts: ' +
        '"<marker>" and its target.'
    )
  const orphans = [...found].filter((m) => !known.has(m))
  if (orphans.length)
    problems.push(
      `The model carries ${[...orphans].map((m) => `[${m}]`).join(', ')}, which no assumption of this product ` +
        'explains: write assumptions only with assume, and remove a marker you wrote by hand.'
    )
  return problems.length
    ? { ok: false, detail: problems.join(' ') }
    : {
        ok: true,
        detail: rows.length ? `${rows.length} assumption(s) in the model.` : 'No assumptions recorded.'
      }
}
