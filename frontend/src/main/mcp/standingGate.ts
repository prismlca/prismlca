/**
 * Which models an external agent's call changes, for the session that holds its first change to a model whose
 * standing it has not heard (McpSession `standingFirst`), and the answer that holds it.
 *
 * A model is named in the arguments, and the chat's fence knows which of those a writing call changes
 * (`writeRole`: not the supplier of an input it links). An input a tag selection names by its uid alone is
 * changed in whichever model holds it, which only the backend can say. A call that names neither changes the
 * session's own model — unless it lands in no model at all (`NO_MODEL`). Window actions change no model. A name
 * reaches the model a write would reach (`reachedBy`): exact, else the one whose letters and digits match.
 */
import { TOOL_BY_NAME, type ToolCtx } from '../ai/tools'
import type { ModelStanding, StandingTarget } from '../ai/tools/context'
import { ACTION_PARAM } from '../ai/tools/effects'
import { fgDb } from '../ai/tools/format'
import { namedDatabases, writeRole, type KindOf } from '../ai/modelScope'

/**
 * Writes that land in no model: methods and method families belong to the workspace (an accepted model notices a
 * changed one when it is accepted again, not at the edit), a created or copied model is a new one, and the report
 * is not part of what an acceptance holds (backend engine/model_fingerprint.py).
 */
const NO_MODEL: Record<string, readonly string[] | '*'> = {
  edit_lcia_method: '*',
  manage_method_family: '*',
  manage_model: ['create', 'duplicate'],
  report_edit: '*',
  report_outline: '*'
}

/** The models this call changes: by name, or as the holder of an input named by its uid alone. */
export function changedModels(tool: string, args: Record<string, unknown>, ctx: ToolCtx): StandingTarget[] {
  if (TOOL_BY_NAME[tool]?.surface === 'ui') return []
  const rule = Object.hasOwn(NO_MODEL, tool) ? NO_MODEL[tool] : undefined
  const param = Object.hasOwn(ACTION_PARAM, tool) ? ACTION_PARAM[tool] : undefined
  const given = param ? args[param] : undefined
  const action = typeof given === 'string' ? given.trim() : ''
  if (rule === '*' || (rule && action && rule.includes(action))) return []
  const named = namedDatabases(args)
    .filter((n) => writeRole(tool, n) === 'target')
    .map((n) => n.name)
  const inputs = inputsByUidAlone(args).map((uid) => ({ uid }))
  if (named.length || inputs.length) return [...named, ...inputs]
  const own = fgDb(args, ctx)
  return own ? [own] : []
}

/** Inputs a tag selection (`keys`, also inside `assignments`) names by uid without naming their model. */
function inputsByUidAlone(args: Record<string, unknown>): string[] {
  const out = new Set<string>()
  const visit = (v: unknown, field: string, depth: number): void => {
    if (depth > 6 || !v || typeof v !== 'object') return
    for (const [k, inner] of Object.entries(v)) {
      if (Array.isArray(v) && field === 'keys' && inner && typeof inner === 'object') {
        const key = inner as Record<string, unknown>
        const named = typeof key.database === 'string' && key.database.trim()
        if (typeof key.uid === 'string' && key.uid.trim() && !named) out.add(key.uid.trim())
      }
      visit(inner, Array.isArray(v) ? field : k, depth + 1)
    }
  }
  visit(args, '', 0)
  return [...out]
}

/** The model a target reaches: a name as a write resolves it against the database list, an input as it is. */
export async function reachedBy(target: StandingTarget, kindOf: KindOf): Promise<StandingTarget> {
  if (typeof target !== 'string') return target
  return (await kindOf(target).catch(() => undefined))?.name ?? target
}

/**
 * The key a session remembers what it was told by: a model's exact name, and a spelling once it is known which
 * model it reaches. Never folded — `Soap` and `SOAP` can be two models, and a write naming one exactly reaches
 * that one.
 */
export function toldKey(target: StandingTarget): string {
  return typeof target === 'string' ? `model:${target}` : `input:${target.uid}`
}

/** The answer of a call held until the agent has heard where the models it changes stand. */
export function heldAnswer(held: ModelStanding[]): string {
  const names = held.map((s) => `\`${s.database}\``).join(' and ')
  const notes = held.length === 1 ? held[0].note : held.map((s) => `\`${s.database}\`: ${s.note}`).join(' ')
  return (
    `This call did not run: it is this session's first change to ${names}, and where ` +
    `${held.length === 1 ? 'that model stands' : 'they stand'} comes first. ${notes} If the user asked for ` +
    `this change, send the same call again and it runs.`
  )
}
