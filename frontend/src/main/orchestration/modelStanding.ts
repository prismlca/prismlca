/**
 * Where a model stands in an orchestration portfolio, told to the assistant in the chat and to an external agent
 * before they change it. A model a batch run built that waits for review or is accepted goes outdated with the
 * first change outside a run (backend orchestration/bindings.py `edited`). The bar above the canvas tells the
 * person (views/orchestration/ModelStandingBar.tsx). This tells the model, through the core's `modelStanding` hook:
 * in the chat before each turn, in an MCP session's orientation, and in the answers of `get_current_model` and of
 * opening another model. An MCP session that has not heard it for a model holds its first change to it once
 * (mcp/sessions.ts `standingFirst`).
 *
 * Only with the mode switched on: switched off, nothing is asked. A model no run built, or one a run is building,
 * has nothing to tell, and neither has a read that fails: the note is advice, and its absence stops no tool.
 */
import type { ApiRaw } from '../ai/execute'
import type { ModelStanding, StandingTarget } from '../ai/tools/context'

/** The backend's answer for one model (`GET /api/v1/orchestration/model`, review_routes.py). */
interface Binding {
  state: string
  stale_reason: string | null
  portfolio: { name: string }
  product: { name: string | null }
}

/** What a model reads about a model of a portfolio; null for a state nobody changes it in (being built). */
export function standingNote(b: Binding): Omit<ModelStanding, 'database'> | null {
  const built = `A batch run of the orchestration mode built this model${b.product.name ? ` for the product “${b.product.name}”` : ''}`
  const where = `portfolio “${b.portfolio.name}”`
  const asked =
    'Make a change the user asks for, then tell them it marked the model outdated; ask the user before a change they did not ask for.'
  // Who brings it back, not how: a new run, or "Back to review" for a change made outside a run. Either way the
  // person does it on the Orchestration page; no tool of the assistant's does, `review_model` included.
  if (b.state === 'accepted')
    return {
      atStake: true,
      note:
        `${built}, and it is accepted in ${where}. Any change to it marks it outdated, and it counts as accepted again ` +
        `only once the person has brought it back to review on the Orchestration page and accepted it there; no tool ` +
        `of yours does that. ${asked}`
    }
  if (b.state === 'needs_review')
    return {
      atStake: true,
      note:
        `${built}, and it waits for review in ${where}. Any change to it marks it outdated and takes it out of that ` +
        `review; only the person brings it back, on the Orchestration page, and no tool of yours does that. ${asked}`
    }
  if (b.state === 'stale') {
    const why = b.stale_reason?.trim() ? ` (${b.stale_reason.trim().replace(/\.$/, '')})` : ''
    return {
      atStake: false,
      note:
        `${built}, and it is outdated in ${where}${why}. Only the person brings it back to review, on the ` +
        `Orchestration page; no tool of yours does that, and a further change does not alter it.`
    }
  }
  return null
}

/**
 * The hook for the chat and for MCP sessions, reading through the transport it is handed. `on`: the mode's switch.
 * null when the backend says there is nothing to tell; undefined when it was not asked (switched off) or did not
 * answer, so a session does not take the silence for an answer.
 */
export function modelStandingReader(
  on: () => boolean
): (apiRaw: ApiRaw, target: StandingTarget) => Promise<ModelStanding | null | undefined> {
  return async (apiRaw, target) => {
    const query: Record<string, string> =
      typeof target === 'string' ? { database: target } : { uid: target.uid }
    if (!on() || !Object.values(query)[0]) return undefined
    try {
      const { status, body } = await apiRaw(
        'GET',
        `/api/v1/orchestration/model?${new URLSearchParams(query)}`
      )
      if (status >= 400 || !body || typeof body !== 'object' || !('model' in body)) return undefined
      const { model, database } = body as { model: Binding | null; database?: unknown }
      // The model the backend answered for: the name asked about, or the model holding the input.
      const at =
        typeof database === 'string' && database ? database : typeof target === 'string' ? target : ''
      const note =
        model && typeof model === 'object' && model.portfolio && model.product ? standingNote(model) : null
      return note && at ? { ...note, database: at } : null
    } catch {
      return undefined
    }
  }
}
