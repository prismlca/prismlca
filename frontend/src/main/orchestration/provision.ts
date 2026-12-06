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
 */
import { randomUUID } from 'node:crypto'

import { CoreError, createModel, databases, modelBorn, setStudy, type Transport } from './coreCalls'
import { tasks, type Briefing, type TaskRecord } from './runRecords'

export type Provisioned = { database: string } | { conflict: string }

const fold = (s: string): string => s.toLowerCase().replace(/[^\p{L}\p{N}]/gu, '')

/** A model name from the product's name: one line, no slash, not taken (names compare loosely, as the
 *  backend resolves them). */
export function modelName(product: string, taken: string[]): string {
  const base =
    product
      .replace(/[\u0000-\u001f\u007f]+/g, ' ')
      .replace(/\//g, '-')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 120) || 'Product'
  const used = new Set(taken.map(fold))
  if (!used.has(fold(base))) return base
  for (let n = 2; ; n++) {
    const name = `${base} (${n})`
    if (!used.has(fold(name))) return name
  }
}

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

export async function provision(api: Transport, task: TaskRecord, briefing: Briefing): Promise<Provisioned> {
  const bound = await tasks.binding(api, task.id)
  if (bound) {
    const now = await modelBorn(api, bound.birth)
    if (!now)
      return {
        conflict: `The model this product was built in (“${bound.database}”) is gone; whether to build it anew is a person's call.`
      }
    await tasks.bind(api, task, now, bound.birth)
    return { database: now }
  }
  const product =
    task.product_name || String(briefing.product.fields.name ?? briefing.product.key ?? 'Product')
  const planned = await tasks.planOperation(api, task.id, {
    name: modelName(
      product,
      (await databases(api)).map((d) => d.name)
    ),
    birth: birthId()
  })
  const target = planned.target as { name: string; birth: string }
  let database = await modelBorn(api, target.birth)
  if (!database) {
    // The name was free when the step was planned; taken since by someone else's model, the birth id
    // still tells ours apart, so the step takes the next free name instead of stopping.
    database = modelName(
      target.name,
      (await databases(api)).map((d) => d.name)
    )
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
  try {
    await tasks.bind(api, task, database, target.birth)
  } catch (e) {
    if (e instanceof CoreError && e.code === 'binding_conflict') {
      await tasks.closeOperation(api, planned.id, 'conflict', e.message)
      return { conflict: e.message }
    }
    throw e
  }
  await tasks.closeOperation(api, planned.id, 'done')
  return { database }
}
