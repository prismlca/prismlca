/**
 * Whether a model has been built further than its review reaches — said in the chat's health check.
 *
 * The prompt asks for a review once a model of several processes is built, but that is one sentence in a long
 * prompt, and a run can end on a clean health check with nothing in view that says a review is still missing.
 * The health check is the call a build ends on and whose answer the model works through, so the reminder rides
 * there: once the model has at least three processes and the in-app assistant has made at least twelve structural
 * changes since the model's latest review — or at all, with none on record.
 *
 * Structural changes, not tool calls: reads, searches and calculations say nothing about whether a review still
 * covers the model, and counting them would ask for a second paid review after most rounds of fixes. A build is a
 * few dozen structural changes; the fixes after a review are mostly fewer than ten. The backend counts them over
 * the whole audit log against the review log (`engine/review_lag.py`), so the count holds across chats and after
 * a compaction, and leaves out the user's own edits and an external client's: a model this chat did not build or
 * change gets no reminder because someone asked a question about it.
 *
 * Chat only: an MCP client has no reviewer (`review_model` is not in its catalogue), and neither has a chat whose
 * user switched the tool off — `ctx.review` is unset in both, and the health check then answers as before.
 */
import type { ToolCtx } from '../context'

/** Fewer processes than this is the quick figure the prompt exempts from a review. */
export const REVIEW_DUE_MIN_PROCESSES = 3
/** Structural changes by the in-app assistant since the latest review (or ever) from which a review is due. */
export const REVIEW_DUE_MIN_CHANGES = 12

/** The sentence: no review on record (`latestDay` null), or one the model has outgrown since. */
export function reviewDueText(processes: number, changes: number, latestDay: string | null): string {
  if (latestDay === null)
    return (
      `No review by the reviewer is on record for this model, and it now has ${processes} processes after ` +
      `${changes} structural changes (processes created or deleted, inputs added or removed). Call review_model ` +
      'with code and method before you present its results — a model of several processes is reviewed once it ' +
      'is built, whatever the request.'
    )
  return (
    `The model has had ${changes} structural changes since its latest review (${latestDay}). Call review_model ` +
    'again before you present its results — the reviewer sees its previous findings.'
  )
}

/** `health` with `review_due` right after its summary, where it is read before the list of findings. */
function withField(health: Record<string, unknown>, text: string): Record<string, unknown> {
  if (!('summary' in health)) return { review_due: text, ...health }
  const out: Record<string, unknown> = {}
  for (const [key, value] of Object.entries(health)) {
    out[key] = value
    if (key === 'summary') out.review_due = text
  }
  return out
}

/**
 * The health check's answer, with `review_due` when a review is due (see the module comment); otherwise, and
 * whenever a log cannot be read, the answer unchanged — the reminder is an aid and must never cost the check.
 */
export async function withReviewDue(ctx: ToolCtx, db: string, health: unknown): Promise<unknown> {
  if (!ctx.review || ctx.external) return health
  if (!health || typeof health !== 'object' || Array.isArray(health)) return health
  const processes = (health as { activities?: unknown }).activities
  if (typeof processes !== 'number' || processes < REVIEW_DUE_MIN_PROCESSES) return health
  try {
    const lag: unknown = await ctx.api(
      'GET',
      `/api/v1/provenance/review/lag?database=${encodeURIComponent(db)}`
    )
    if (!lag || typeof lag !== 'object') return health
    const { structural_changes: changes, latest } = lag as { structural_changes?: unknown; latest?: unknown }
    if (typeof changes !== 'number' || changes < REVIEW_DUE_MIN_CHANGES) return health
    const day = typeof latest === 'string' && latest ? latest.slice(0, 10) : null
    return withField(health as Record<string, unknown>, reviewDueText(processes, changes, day))
  } catch {
    return health
  }
}
