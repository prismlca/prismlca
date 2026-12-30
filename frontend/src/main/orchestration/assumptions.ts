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
 * still stands in the model. The worker's own assumptions are replaced and dropped the same way: a new
 * wording is not a second assumption to keep.
 *
 * Editing a comment or description with the chat's tools keeps the blocks of the assumptions that stand
 * (blockGuard.ts); the writes made here pass that guard as they are.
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
import { attempts, isStanding, tasks, type Assumption, type AssumptionTarget } from './runRecords'
import type { ToolDeps } from './tool'

const MARKER = /\[(A-[0-9a-f]{6})\]/g
const oneLine = (s: unknown): string => (typeof s === 'string' ? s.replace(/\s+/g, ' ').trim() : '')
/** A part of the block as a sentence: its own full stop, never a second one after the worker's. */
const sentence = (s: string): string => (/[.!?…]$/.test(s) ? s : `${s}.`)

/** The block for one assumption: one line, starting with its marker. */
export function assumptionBlock(
  id: string,
  a: {
    statement: string
    value?: number | null
    unit?: string
    basis?: string
    knowledge_id?: string
    range?: { low: number; high: number; range_basis?: string | null }
  }
): string {
  const parts = [`[${id}] ${sentence(oneLine(a.statement))}`]
  if (typeof a.value === 'number' && Number.isFinite(a.value))
    parts.push(`Value: ${a.value}${a.unit ? ` ${oneLine(a.unit)}` : ''}.`)
  if (a.range) {
    const why = oneLine(a.range.range_basis)
    parts.push(
      `Plausible: ${a.range.low} to ${a.range.high}${a.unit ? ` ${oneLine(a.unit)}` : ''}${why ? ` (${why})` : ''}.`
    )
  }
  if (a.basis) parts.push(`Basis: ${sentence(oneLine(a.basis))}`)
  if (a.knowledge_id) parts.push(`Knowledge: ${sentence(oneLine(a.knowledge_id))}`)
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

/** The bodies this module writes into the model: the worker's guard (blockGuard.ts) passes them as they
 *  are, so a block taken out here stays out. Held by identity, so nothing a model sends can claim it. */
const ownBodies = new WeakSet<object>()

export const writtenByAssume = (body: unknown): boolean =>
  typeof body === 'object' && body !== null && ownBodies.has(body)

async function writeText(api: Transport, t: AssumptionTarget, value: string): Promise<void> {
  const own: Transport = (method, path, body, headers) => {
    if (typeof body === 'object' && body !== null) ownBodies.add(body)
    return api(method, path, body, headers)
  }
  if (t.kind === 'parameter') await setParameterDescription(own, t.database, t.name, value)
  else if (t.kind === 'process') await setProcessComment(own, t.database, t.code, value)
  else await setExchangeComment(own, t.database, t.code, t.exchange, value)
}

const where = (t: AssumptionTarget): string =>
  t.kind === 'parameter'
    ? `the description of parameter “${t.name}”`
    : t.kind === 'process'
      ? `the comment of process “${t.code}”`
      : `the comment of exchange ${t.exchange} in process “${t.code}”`

/** Take a replaced or dropped block out of the model: the line carrying its marker goes from its target. */
async function removeLine(api: Transport, t: AssumptionTarget, marker: string, db: string): Promise<void> {
  const target = { ...t, database: db }
  const now = await currentText(api, target)
  if ('text' in now && markersIn(now.text).includes(marker))
    await writeText(api, target, stripMarker(now.text, marker))
}

/** `assume` with `adapts` and `drop`: an assumption of the model — inherited or its own — does not hold
 *  for this product. */
async function dropAssumption(
  args: Record<string, unknown>,
  deps: ToolDeps,
  ctx: ToolCtx
): Promise<Record<string, unknown> | string> {
  const marker = oneLine(args.adapts)
  if (!marker) return 'drop needs adapts: the marker of the assumption, as it stands in the model.'
  const why = oneLine(args.statement)
  if (!why) return 'drop needs a statement: why the assumption does not hold for this product.'
  const out = await knowledge.drop(deps.api, deps.attemptId, marker, why)
  await removeLine(turnTransport(ctx), out.dropped.target, marker, ctx.activeDb ?? '')
  const by = out.replaced_by
  return {
    dropped: marker,
    removed_from: where(out.dropped.target),
    ...(by
      ? { note: `[${marker}] had been replaced by [${by}] already, which stands: only its old line went.` }
      : {})
  }
}

/** Where an assumption goes: its target, or — adapting one without a whole target — where the one it
 *  replaces stands, which the worker knows only by its marker. A marker that no longer stands still gives
 *  its target, so the record's refusal says what became of it. */
async function targetOf(
  args: Record<string, unknown>,
  adapts: string | undefined,
  deps: ToolDeps,
  database: string
): Promise<AssumptionTarget | string> {
  const target = cleanTarget(args.target, database)
  if (typeof target !== 'string' || !adapts) return target
  const same = (await tasks.assumptions(deps.api, deps.taskId)).filter((a) => (a.marker ?? a.id) === adapts)
  const named = same.find(isStanding) ?? same.at(-1)
  return named ? { ...named.target, database } : target
}

/** `assume`: record the assumption, write its block into the model, mark it written. */
export async function renderAssumption(
  args: Record<string, unknown>,
  deps: ToolDeps,
  ctx: ToolCtx
): Promise<Record<string, unknown> | string> {
  if (args.drop === true) return dropAssumption(args, deps, ctx)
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
  const range = {
    low: typeof args.low === 'number' ? args.low : undefined,
    high: typeof args.high === 'number' ? args.high : undefined,
    range_basis: oneLine(args.range_basis) || undefined
  }
  const record = { target, statement, ...extra, ...range, adapts }
  const row = await attempts.assume(deps.api, deps.attemptId, record)
  const block = assumptionBlock(row.id, { statement, ...extra, range: row.range })
  // Adapting: the replaced line goes where the new block is written, or from its own target.
  const old = row.adapts
  const text = old && sameTarget(old.target, target) ? stripMarker(before.text, old.marker) : before.text
  await writeText(model, target, mergeBlock(text, row.id, block))
  if (old && !sameTarget(old.target, target)) await removeLine(model, old.target, old.marker, target.database)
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

/** The gate `assumptions_in_model`: every assumption that stands is in the model at its target (one of the
 *  same statement is enough, so an assumption recorded again on a rebuilt exchange replaces the old one),
 *  every marker in the model belongs to a record of this task, no inherited block stands in it unchecked,
 *  and none that was replaced or dropped is left in it. */
export async function checkAssumptions(
  api: Transport,
  database: string,
  all: Assumption[]
): Promise<{ ok: boolean; detail: string }> {
  const problems: string[] = []
  const rows = all.filter((r) => !r.inherited_from && isStanding(r))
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
      `${last.row.id} (“${last.row.statement}”): ${last.why} Record it again with assume and adapts: ` +
        `"${last.row.id}" on its current target; if it no longer holds, adapts: "${last.row.id}" with ` +
        'drop: true and why.'
    )
  }
  const markerOf = (r: Assumption): string => r.marker ?? r.id
  const known = new Set(all.map(markerOf))
  const standing = new Set(all.filter(isStanding).map(markerOf))
  const found = await modelMarkers(api, database)
  const unchecked = inherited.filter((r) => isStanding(r) && found.has(markerOf(r)))
  if (unchecked.length)
    problems.push(
      `${unchecked.map((r) => `[${r.marker}] (“${r.statement}”)`).join(', ')} came with the copied model and ` +
        'still stand as they were. Check each for this product: assume with adapts: "<marker>" records it ' +
        "again (the same or this product's value); with adapts and drop: true it goes, if it does not apply."
    )
  // Gone with an edit, nobody said why: each one it came with is checked, so a removal is a drop with its reason.
  const gone = inherited.filter((r) => r.state === 'pending' && !found.has(markerOf(r)))
  if (gone.length)
    problems.push(
      `${gone.map((r) => `[${r.marker}] (“${r.statement}”)`).join(', ')} came with the copied model and ` +
        'are no longer in it, without a word why. For each: if it does not apply to this product, assume with ' +
        'adapts: "<marker>", drop: true and the statement saying why; if it does, assume it again with adapts: ' +
        '"<marker>" and its target.'
    )
  // Settled, yet its marker is still in the model: a line typed back by hand, or one whose removal failed.
  const left = all.filter((r) => !isStanding(r) && found.has(markerOf(r)) && !standing.has(markerOf(r)))
  const leftMarkers = [...new Set(left.map(markerOf))]
  if (leftMarkers.length)
    problems.push(
      `${leftMarkers
        .map((m) => {
          const r = left.find((x) => markerOf(x) === m)!
          const by = typeof r.body?.adapted_as === 'string' ? `replaced by [${r.body.adapted_as}]` : 'dropped'
          return `[${m}] (“${r.statement}”, ${by})`
        })
        .join(', ')} no longer stand, but the model still carries their markers: assume with adapts: ` +
        '"<marker>" and drop: true takes the line out.'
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
