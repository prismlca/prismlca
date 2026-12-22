/**
 * Providing a task's model: the one deterministic writing step of a batch run besides `assume`, so it is
 * journaled. Before anything is written, an operation names its target — the model's name and a birth id
 * nobody else has — and every write of the step carries the operation's id as its turn, so the audit log
 * files it under the step.
 *
 * Taken up again after an interruption, the step looks for its outcome instead of repeating it: the model
 * born with its birth id is the task's model, whatever it is called by now; only when there is none is it
 * created. The study prefill and the binding are set-to-a-value steps, safe to repeat. A model that was
 * bound and has since been deleted is a conflict a person decides.
 *
 * A follower whose start is a copy (precedents.py) gets its model as a copy of the released model, under the
 * same journal: the copy carries the birth id and is marked pending until it is whole, so a copy cut off is
 * found half made, deleted and made again. Once bound, what the copy came with is recorded for the follower
 * — its assumptions, moved to the copy's codes, and its knowledge uses — before its first attempt.
 *
 * A model the step made is filed in the portfolio's folder of the model list (portfolioFolder.ts) before it
 * is bound, so a step taken up again files it again; a model already bound stays where a person put it.
 */
import { randomUUID } from 'node:crypto'

import { modelMarkers } from './assumptions'
import { precedents } from './consistencyRecords'
import { fileInPortfolioFolder } from './portfolioFolder'
import {
  bornState,
  copyMap,
  copyModel,
  CoreError,
  createModel,
  namesLike,
  deleteModel,
  modelBorn,
  setStudy,
  type Transport
} from './coreCalls'
import { tasks, type Briefing, type TaskRecord } from './runRecords'

export type Provisioned = { database: string } | { conflict: string }

const fold = (s: string): string => s.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')

/** A model name from the product's name: one line, no slash, not taken (names compare loosely, as the
 *  backend resolves them). */
export function modelName(product: string, taken: string[]): string {
  const base = baseName(product)
  const used = new Set(taken.map(fold))
  if (!used.has(fold(base))) return base
  for (let n = 2; ; n++) {
    const name = `${base} (${n})`
    if (!used.has(fold(name))) return name
  }
}

/** The product's name as a model name: one line, no slash, at most 120 characters. */
export const baseName = (product: string): string =>
  product
    .replace(/[\u0000-\u001f\u007f]+/g, ' ')
    .replace(/\//g, '-')
    .replace(/\s+/g, ' ')
    .trim()
    .slice(0, 120) || 'Product'

/** A free model name for the product, asking the workspace only for the names it could clash with. */
const freeName = async (api: Transport, product: string): Promise<string> =>
  modelName(product, await namesLike(api, baseName(product)))

const birthId = (): string => `orc-${randomUUID().replace(/-/g, '').slice(0, 24)}`

/** What the study says before the worker writes a word: the profile's purpose, unit, boundary, market. */
export function studyPrefill(profile: Briefing['profile']['body']): Record<string, string> {
  const fu = profile.functional_unit ?? {}
  const fields: Record<string, string> = {
    goal: profile.purpose ?? '',
    functional_unit: [fu.primary, fu.secondary ? `also reported ${fu.secondary}` : '']
      .filter(Boolean)
      .join('; '),
    system_boundaries: profile.boundary ?? '',
    geography: profile.country_of_sale ?? ''
  }
  return Object.fromEntries(Object.entries(fields).filter(([, v]) => v.trim()))
}

/** Record what the copy came with, once, before the follower's first attempt (safe to repeat). */
async function inherit(api: Transport, task: TaskRecord, database: string): Promise<void> {
  const mapping = await copyMap(api, database)
  await precedents.inherit(api, task, mapping, [...(await modelMarkers(api, database))])
}

/** How long a copy refused with "database is locked" waits before it is made again. A long read or another
 *  write can hold the store longer than a write waits for it; a step that is safe to repeat should not end a
 *  product. */
export const LOCKED_WAITS_MS = [2_000, 5_000, 10_000]
const locked = (e: unknown): boolean => /database is locked/i.test(e instanceof Error ? e.message : String(e))

/** Take a step that looks for its own outcome first, again from its beginning while the store is locked.
 *  The whole step and not only its main write: clearing away what the refused one left is a write as well. */
async function pastLocks<T>(step: () => Promise<T>): Promise<T> {
  for (const wait of LOCKED_WAITS_MS) {
    try {
      return await step()
    } catch (e) {
      if (!locked(e)) throw e
      await new Promise((r) => setTimeout(r, wait))
    }
  }
  return step()
}

/** Make the copy, or find the one made before an interruption; a half-made one is deleted and made again. */
async function makeCopy(
  api: Transport,
  source: string,
  target: { name: string; birth: string },
  op: string
): Promise<string> {
  const before = await bornState(api, target.birth)
  if (before.database && !before.pending) return before.database
  if (before.database) await deleteModel(api, before.database, op)
  const name = await freeName(api, target.name)
  try {
    await copyModel(api, source, name, target.birth, op)
  } catch (e) {
    // A copy whose answer was lost may still have finished: the birth id tells.
    const made = await bornState(api, target.birth).catch(() => null)
    if (made?.database && !made.pending) return made.database
    throw e
  }
  return name
}

/**
 * @param halted whether the run was stopped now; asked only while the portfolio's earlier models are taken
 *   into its new folder, which may be many writes. The step's own few writes finish.
 */
export async function provision(
  api: Transport,
  task: TaskRecord,
  briefing: Briefing,
  halted: () => boolean = () => false
): Promise<Provisioned> {
  const copyOf = briefing.start?.strategy === 'copy' ? briefing.start.precedent?.database : undefined
  const bound = await tasks.binding(api, task.id)
  if (bound) {
    const now = await modelBorn(api, bound.birth)
    if (!now)
      return {
        conflict: `The model this product was built in (“${bound.database}”) is gone; whether to build it anew is a person's call.`
      }
    await tasks.bind(api, task, now, bound.birth)
    // Bound, but stopped before what the copy came with was recorded (that record names the copy's original):
    // again — also for a fresh copy after an earlier attempt's model was deleted.
    if (copyOf && !bound.cloned_from) await inherit(api, task, now)
    return { database: now }
  }
  const product =
    task.product_name || String(briefing.product.fields.name ?? briefing.product.key ?? 'Product')
  const planned = await tasks.planOperation(api, task.id, {
    name: await freeName(api, product),
    birth: birthId(),
    ...(copyOf ? { copy_of: copyOf } : {})
  })
  const target = planned.target as { name: string; birth: string; copy_of?: string }
  if (target.copy_of && !copyOf) {
    // Planned as a copy, but the start was decided again since (its precedent deleted or outdated during a
    // pause): never the journaled name, which another model may carry now. The step is planned anew.
    const made = await bornState(api, target.birth).catch(() => null)
    if (!made?.database || made.pending) {
      if (made?.database) await deleteModel(api, made.database, planned.id)
      await tasks.closeOperation(api, planned.id, 'conflict', 'Its precedent is no longer a released model.')
      return provision(api, task, briefing, halted)
    }
  }
  let database = target.copy_of ? null : await modelBorn(api, target.birth)
  if (target.copy_of) {
    // The source as its binding names it now (the briefing's start follows renames), not the name journaled
    // when the step was planned: a model may have taken that name since.
    const source = copyOf ?? target.copy_of
    try {
      database = await pastLocks(() => makeCopy(api, source, target, planned.id))
    } catch (e) {
      const why = e instanceof Error ? e.message : String(e)
      await tasks.closeOperation(api, planned.id, 'conflict', why)
      return { conflict: `The model “${source}” could not be copied as this product's start: ${why}` }
    }
  } else if (!database) {
    // The name was free when the step was planned; taken since by someone else's model, the birth id
    // still tells ours apart, so the step takes the next free name instead of stopping.
    database = await freeName(api, target.name)
    try {
      await createModel(api, database, target.birth, planned.id)
    } catch (e) {
      // A creation whose answer was lost may still have happened: the birth id tells.
      const made = await modelBorn(api, target.birth).catch(() => null)
      if (made) database = made
      else {
        await tasks.closeOperation(api, planned.id, 'conflict', e instanceof Error ? e.message : String(e))
        return { conflict: `The model could not be created: ${e instanceof Error ? e.message : String(e)}` }
      }
    }
  }
  const prefill = studyPrefill(briefing.profile.body)
  if (Object.keys(prefill).length) await setStudy(api, database, prefill, planned.id)
  await fileInPortfolioFolder(api, briefing.run.portfolio_id, database, halted)
  try {
    await tasks.bind(api, task, database, target.birth)
  } catch (e) {
    if (e instanceof CoreError && e.code === 'binding_conflict') {
      await tasks.closeOperation(api, planned.id, 'conflict', e.message)
      return { conflict: e.message }
    }
    throw e
  }
  if (target.copy_of) await inherit(api, task, database)
  await tasks.closeOperation(api, planned.id, 'done')
  return { database }
}
