/**
 * The tool executor: one place that builds a `ToolCtx` and runs a tool call with every rule the chat
 * loop used to enforce inline — unknown tool, switched-off tool, stop pressed, foreign serialisation
 * in the arguments, the byte-identical-repeat guard, the schema check and the empty-argument rule,
 * the result shapes a tool may return, and the "did this change the model" verdict that triggers a
 * canvas reload.
 *
 * Extracted from agent.ts so a second caller — the MCP server for external agents — runs
 * a tool under exactly the same rules as the chat. Copying the `ToolCtx` construction would not have
 * been enough: `disabledTools` was checked at dispatch (agent.ts:1268), the turn header was set in the
 * `api` closure, and the run memory (`inspected`, `searched`) lived in the loop. Whatever the chat
 * learns about safe execution, an external client must get for free — and vice versa.
 *
 * What stays with the caller: the trace, the events it emits, how it caps a result for its own
 * context window, and what it does with an image or a transcript. Those differ between a chat turn
 * and an MCP call, and neither is a rule about running a tool.
 */
import { MUTATING_TOOLS, TOOL_BY_NAME, type Tool, type ToolCtx } from './tools'
import type { ModelStanding, StandingTarget } from './tools/context'
import {
  makeRepeatGuard,
  stripOwnClosingTags,
  toolNamesInArgs,
  xmlInArgs,
  type RepeatGuard
} from './toolGuards'
import { validateToolArgs } from './argSchema'
import { withoutEmptyArgs } from './emptyArgs'
import { changesStructure, effectOf, type ToolEffect } from './tools/effects'
import { ApiError, apiError } from '../../shared/backendError'
import { clampResearchQuestions } from '../../shared/aiDefaults'
import {
  ignoredDatabase,
  kindMap,
  kindsPerCall,
  ownModelForEmptyDatabase,
  scopeRefusal,
  type ModelScope
} from './modelScope'
import { argumentsProblem, argumentsRefusal } from './toolArguments'
import { aiLog } from './aiLog'
import { noteScored } from './tools/advice/scored'

/** Raw backend request, as main's `apiRequest` provides it (status + body, never throws on HTTP errors). */
export type ApiRaw = (
  method: string,
  path: string,
  body?: unknown,
  extraHeaders?: Record<string, string>
) => Promise<{ status: number; body: unknown }>

export interface ToolSessionOpts {
  apiRaw: ApiRaw
  /**
   * Headers every backend call of this session carries — evaluated per call, because the MCP server
   * changes the turn id between calls while the chat keeps one for the run. `X-Prism-Turn` groups a
   * turn's commands for undo; `X-Prism-Client` names the external client in the audit log.
   */
  headers: () => Record<string, string>
  /** The UI round-trip (renderer), already bound to the run/session it belongs to. */
  ui: ToolCtx['ui']
  activeDb: string | null
  /**
   * The in-app chat's model fence (modelScope.ts). Absent = not fenced, which is what an MCP session
   * is: an external agent works across models on purpose.
   */
  modelScope?: ModelScope
  /** Tools switched off — not offered AND not executed, whatever a model remembers. */
  disabledTools?: Iterable<string>
  /**
   * Tools this session runs beyond the registry — the MCP-only ones (`mcp/ownTools.ts`). They pass
   * through every check a registry tool passes; the chat passes none.
   */
  extraTools?: Readonly<Record<string, Tool>>
  /** An external agent's session (MCP), see `ToolCtx.external`. */
  external?: boolean
  /** The escape sentence the repeat guard tells the model after the third identical call. */
  repeatEscape?: string
  model?: string
  webSearchAllowed?: boolean
  distancesAvailable?: boolean
  distances?: ToolCtx['distances']
  eurostatAvailable?: boolean
  eurostat?: ToolCtx['eurostat']
  libraryDbs?: string[]
  backgroundDbs?: string[]
  preferredBackground?: string
  maxResearchQuestions?: number
  research?: ToolCtx['research']
  researchWeb?: ToolCtx['researchWeb']
  review?: ToolCtx['review']
  /**
   * Runs after every dispatch check and before the tool: the caller's policy — an approval card, a
   * "the app is busy" gate. Throw to refuse the call with that message. `effect` is the effects
   * table's verdict for this (tool, action).
   */
  beforeRun?: (name: string, args: Record<string, unknown>, effect: ToolEffect) => Promise<void>
  appState?: ToolCtx['appState']
  /**
   * Where a model stands beyond the model itself (`ToolCtx.modelStanding`), read through the transport it is
   * handed: the session binds its own, headers and all. Absent = nothing to tell.
   */
  modelStanding?: (apiRaw: ApiRaw, target: StandingTarget) => Promise<ModelStanding | null | undefined>
  /**
   * The session's own end (disconnect, server stop): checked before every backend request, so a
   * tool that is mid-way through several writes stops between them — and after every wait
   * (approval card, question) before the tool runs at all.
   */
  signal?: AbortSignal
}

/** What running one tool call came to. `ok: true` includes a soft refusal the tool RETURNED. */
export type ToolOutcome =
  | {
      ok: true
      /** The string handed back to the model (JSON or prose). */
      result: string
      /** The tool refused inside its own answer (`{"error": …}`): told no, nothing changed. */
      soft?: string
      /** A batch where some items failed (`failedItems`). */
      itemsFailed?: number
      /** A screenshot (data URL) — the caller decides how to hand an image to its model. */
      image?: string
      /** ask_user: the Q + A as Markdown the chat appends to its visible text. */
      transcript?: string
      /** A line a data provider requires to be DISPLAYED (distances attribution). */
      notice?: string
      /** The tool ended the run (`{terminal: true}`): nothing after this call runs. */
      terminal?: boolean
      /** A writing tool ran and was not refused (effects table): the renderer's model-scoped caches
       *  — study, scenarios, audit — are stale. */
      mutated: boolean
      /** The write touched the GRAPH (MUTATING_TOOLS): the canvas must be redrawn as well. */
      graph?: boolean
      /** …and changed which boxes or arrows it draws: the chat fits the view once the turn is over. */
      structure?: boolean
      ms: number
    }
  | { ok: false; error: string; ms: number }

export interface ToolSession {
  /** The context the tools see. MUTABLE by design (`activeDb` after a rename, `unitNoteSaid`). */
  ctx: ToolCtx
  repeats: RepeatGuard
  /**
   * Run one tool call. `rawArgs` is the model's argument string (parsed here, so a broken JSON is an
   * error the model sees) or an already-parsed object (the MCP server hands over structured input).
   */
  run(
    name: string,
    rawArgs: string | Record<string, unknown> | undefined,
    opts?: RunOpts
  ): Promise<ToolOutcome>
}

/** `calculate job="status"|"result"` reads a background job; asking again is the whole point. */
export function isPoll(name: string, args: Record<string, unknown>): boolean {
  return name === 'calculate' && (args.job === 'status' || args.job === 'result')
}

/** Both signals, or whichever exists: the session's (ended, disconnected) and the request's. */
function anySignal(a?: AbortSignal, b?: AbortSignal): AbortSignal | undefined {
  if (a && b) return AbortSignal.any([a, b])
  return a ?? b
}

export interface RunOpts {
  /** Stop pressed / client cancelled: a call queued behind a slow one must not start. */
  signal?: AbortSignal
}

/** The arguments did not pass the tool's own schema (argSchema.ts): the call did not run. */
class ArgumentsRefused extends Error {}

/**
 * Whether a thrown error is a refusal of the call rather than a failure to run it.
 *
 * The backend refuses with a 4xx and its own error code (`group_dimension_exists`, `param_not_found`,
 * `outside_model_scope` …) — the same kind of "no" a tool says by RETURNING `{"error": …}`. Thrown, it
 * used to count as a failure: an `edit_tags create_group` turned down for a twin group read as "failed"
 * in the trace while the same refusal returned by another tool read as "rejected". A 5xx, a network
 * error, a 401 and a 4xx without a code (FastAPI's own 422) stay failures, and so does a 4xx the backend
 * marks `situational`: the call was fine and the app's situation answered it — an index not built yet or
 * busy, an import running, the app moved to another workspace (the MCP session ends on that, sessions.ts),
 * a calculation overtaken by a newer one. The mark sits where the error is raised, so a new one of its
 * kind is classed there, not in a list here. Everything a tool throws itself stays a failure too — only
 * the schema check is counted as a refusal: like the broken-JSON refusal above it, it is a guardrail
 * turning down arguments before anything runs, and the message names the fix.
 */
export function isRefusal(e: unknown): boolean {
  if (e instanceof ArgumentsRefused) return true
  if (!(e instanceof ApiError)) return false
  return e.status >= 400 && e.status < 500 && e.status !== 401 && !!e.code && !e.situational
}

/**
 * A tool that rejects a call usually RETURNS `{"error": …}` instead of throwing (an invalid argument
 * is the model's mistake, not an exception). Surface that message so mistakes can be counted:
 * a model looping on rejected calls otherwise shows up as zero errors.
 */
export function softError(resultStr: string): string | undefined {
  if (!resultStr.startsWith('{')) return undefined
  try {
    const v = JSON.parse(resultStr) as { error?: unknown }
    return typeof v.error === 'string' ? v.error : undefined
  } catch {
    return undefined
  }
}

/**
 * How many items of a BATCH call failed, from the envelope `batchResult` writes.
 *
 * A batch is the one shape where the call succeeds and the work does not. Three of six processes
 * were lost to a dropped socket while the trace said `ok` and the summary line read
 * "54 tool calls" — the run was saved only because the model read the result itself. The status
 * cannot simply become 'error': the other three items WERE applied, and calling that a failure is
 * its own lie. So the count travels beside the status.
 */
export function failedItems(resultStr: string): number | undefined {
  if (!resultStr.startsWith('{')) return undefined
  try {
    const v = JSON.parse(resultStr) as { failed?: unknown; total?: unknown }
    if (typeof v.failed !== 'number' || typeof v.total !== 'number') return undefined
    return v.failed > 0 ? v.failed : undefined
  } catch {
    return undefined
  }
}

/**
 * Append the argument names this tool does not have, when a call has failed.
 *
 * The validation message says what is MISSING and never what is EXTRA, because FastAPI's `detail`
 * only lists the fields it wanted. Measured in a wall-paint run: the model called
 * `calculate` with `codes: [...]` — the batch key that `search_background`, `get_process_details`,
 * `edit_exchange`, `edit_parameter` and `edit_scenario` all take — and was told `code: Field
 * required`. The one word that would have ended it, `codes`, appeared nowhere. A generic sentence
 * here covers every tool, because the schema is right next to the call.
 */
export function withUnknownFields(message: string, rawArgs: string | undefined, tool?: unknown): string {
  const props = (tool as any)?.spec?.function?.parameters?.properties
  if (!props || !rawArgs) return message
  let args: Record<string, unknown>
  try {
    args = JSON.parse(rawArgs)
  } catch {
    return message
  }
  if (!args || typeof args !== 'object') return message
  const unknown = Object.keys(args).filter((k) => !(k in props))
  if (!unknown.length) return message
  return (
    `${message} Also: this tool has no ${unknown.map((k) => `"${k}"`).join(', ')} — ` +
    `it takes ${Object.keys(props)
      .map((k) => `"${k}"`)
      .join(', ')}.`
  )
}

/** `warnings` first in a JSON-object answer (the search answers' placement); a non-object answer gets it as a line on top. */
/** A call's effect: the slot tool's own declaration when it brings one, else the table (tools/effects.ts). */
function effectOfCall(
  tool: Tool | undefined,
  name: string,
  args: Record<string, unknown> | undefined
): ToolEffect {
  if (tool?.effectOf && !Object.hasOwn(TOOL_BY_NAME, name)) return tool.effectOf(args)
  return effectOf(name, args)
}

function withWarning(result: string, remark: string): string {
  try {
    const parsed = JSON.parse(result)
    if (parsed && typeof parsed === 'object' && !Array.isArray(parsed)) {
      const warnings = Array.isArray(parsed.warnings) ? [...parsed.warnings, remark] : [remark]
      return JSON.stringify({ warnings, ...parsed })
    }
  } catch {
    /* not JSON — fall through */
  }
  return `${remark}\n${result}`
}

export function createToolSession(o: ToolSessionOpts): ToolSession {
  const disabled = new Set(o.disabledTools ?? [])
  // Backend call that unwraps the JSON body or throws a readable error for the model to see.
  const api = async (method: string, path: string, body?: unknown): Promise<any> => {
    if (o.signal?.aborted) throw new Error('This session has ended; nothing more is sent to the backend.')
    const { status, body: b } = await o.apiRaw(method, path, body, headers())
    // One shared reading of the failure (message ?? validation detail ?? string body ?? HTTP n,
    // hint appended) — see shared/backendError.ts for why the hint always rides along.
    const failure = apiError(status, b)
    if (failure) throw failure
    return b
  }
  // The fence travels with every backend call of a fenced session, naming the model as it is NOW — after
  // a rename, the new name. Empty = a chat without a model, which may change none.
  const headers = (): Record<string, string> =>
    ctx.scope ? { ...o.headers(), 'X-Prism-Model': encodeURIComponent(ctx.activeDb ?? '') } : o.headers()
  // The raw transport with this session's headers, for a caller's read that wants status and body.
  const sessionRaw: ApiRaw = (method, path, body, extra) =>
    o.apiRaw(method, path, body, { ...headers(), ...extra })
  // Database kinds for the fence (modelScope.ts `kindsPerCall`). Only a fenced call that names another
  // database ever asks. A list that cannot be had refuses the call: "unknown" would let it through.
  const kindsForOneCall = kindsPerCall(async () => {
    const { status, body } = await o.apiRaw('GET', '/api/v1/databases', undefined, headers())
    const kinds = status < 400 ? kindMap(body) : null
    if (!kinds)
      throw new Error(
        'This chat could not check which databases exist, so the call did not run. Send it again.'
      )
    return kinds
  })
  const ctx: ToolCtx = {
    api,
    ui: o.ui,
    activeDb: o.activeDb,
    scope: o.modelScope,
    external: o.external === true,
    model: o.model,
    webSearchAllowed: o.webSearchAllowed,
    distancesAvailable: o.distancesAvailable === true && !!o.distances,
    distances: o.distances,
    eurostatAvailable: o.eurostatAvailable === true && !!o.eurostat,
    eurostat: o.eurostat,
    // The user's own library, when released — search_activities folds these databases into every
    // search and marks their hits as the user's own (see tools/groups/read.ts).
    libraryDbs: o.libraryDbs?.filter(Boolean) ?? [],
    // Absent = the caller did not say (server default); an EMPTY list = every background switched
    // off, and the search tool then says so instead of searching nothing.
    backgroundDbs: o.backgroundDbs?.filter(Boolean),
    preferredBackground: o.preferredBackground || undefined,
    maxResearchQuestions: clampResearchQuestions(o.maxResearchQuestions),
    // Which datasets have been opened with get_process_details — owned by the session; the chat seeds
    // it from the carried transcript so a dataset read in an earlier turn is not asked for twice.
    inspected: new Set<string>(),
    // Which indicators have been scored per model — named in the review dossier; seeded like `inspected`.
    scored: new Map(),
    // Which background searches have already been answered, keyed by content words. Not seeded: a
    // search is cheap to repeat and the note is only worth having while the answer is in view.
    searched: new Map<string, { query: string; hits: number }>(),
    research: o.research,
    researchWeb: o.researchWeb,
    // A reviewer only where the tool is offered: the health check names `review_model` when a review is due.
    review: disabled.has('review_model') ? undefined : o.review,
    appState: o.appState,
    modelStanding: o.modelStanding && ((target) => o.modelStanding!(sessionRaw, target))
  }
  // The byte-identical-repeat guard, shared with the chapter writer (toolGuards.ts).
  const repeats = makeRepeatGuard(
    o.repeatEscape ?? 'answer the user with what you already have.',
    undefined,
    {
      inARow: o.external === true
    }
  )

  const run: ToolSession['run'] = async (name, rawArgs, opts) => {
    const tool: Tool | undefined = Object.hasOwn(TOOL_BY_NAME, name)
      ? TOOL_BY_NAME[name]
      : o.extraTools && Object.hasOwn(o.extraTools, name)
        ? o.extraTools[name]
        : undefined
    const startedAt = Date.now()
    const argText = typeof rawArgs === 'string' ? rawArgs : rawArgs ? JSON.stringify(rawArgs) : ''
    // Set when the repeat guard itself refused: its message is not an answer worth quoting later.
    let guardRefused = false
    const guard = (): void => {
      const blocked = repeats.block(name, argText)
      if (!blocked) return
      guardRefused = true
      throw new Error(blocked)
    }
    try {
      // Arguments that are not a JSON object — usually cut off by the host mid-value — run nothing and
      // come back as an ordinary refusal saying what arrived, so the model resends instead of the run
      // failing. The repeat guard first: the same broken bytes sent again run into its block like any
      // other repeat. No arguments at all is a parameterless call.
      const problem = typeof rawArgs === 'string' && rawArgs.trim() ? argumentsProblem(rawArgs) : null
      if (problem) {
        guard()
        const refusal = argumentsRefusal(name, argText, problem)
        repeats.answered(name, argText, refusal)
        return {
          ok: true,
          result: JSON.stringify({ error: refusal }),
          soft: refusal,
          mutated: false,
          ms: Date.now() - startedAt
        }
      }
      const parsed: Record<string, unknown> =
        typeof rawArgs === 'string' ? (rawArgs.trim() ? JSON.parse(rawArgs) : {}) : (rawArgs ?? {})
      if (!tool) throw new Error(`Unknown tool: ${name}`)
      if (disabled.has(name))
        throw new Error(`Tool ${name} is switched off for this chat (Settings → AI → Tools).`)
      // Stop pressed while an earlier call was running: nothing after it starts — a create_process
      // queued behind a research call must not land.
      const signal = anySignal(o.signal, opts?.signal)
      if (signal?.aborted) throw new Error('Stopped by the user before this call started.')
      // Valid JSON whose strings carry another serialisation's tags (V326) — say so, before the tool
      // rejects a "missing" field that is in fact glued into another one.
      // A closing tag that only echoes the field's own name at the end of its value is repaired, not
      // refused (V436): the route re-encoded the model's XML tool call and left `</cutoff_criteria>`
      // behind — unambiguous, and a refusal cost a round for nothing.
      const repaired = stripOwnClosingTags(parsed)
      if (repaired.length) aiLog(`${name}: stripped the field's own closing tag from ${repaired.join(', ')}`)
      const xml = xmlInArgs(parsed)
      if (xml) throw new Error(xml)
      // The repeat guard files at dispatch, which is synchronous even inside a parallel group — two
      // byte-identical calls in one round still count as two.
      // Polling a job IS the same call again, by design: the guard that catches a model looping on
      // a refused edit must not stop the one legitimate repeat.
      if (!isPoll(name, parsed) && !tool.repeatable) guard()
      // The declared schema, checked here for every tool (argSchema.ts) — after the repeat guard,
      // so a model re-sending the same invalid call still runs into the block instead of the same
      // diagnosis a fourth time, and after the tag check, whose cause outranks any schema symptom.
      const schema = tool.spec.function.parameters
      const invalid = validateToolArgs(name, schema, parsed)
      if (invalid) throw new ArgumentsRefused(invalid)
      // Empty optional fields read as "not given" (emptyArgs.ts). From here on every check and the tool
      // itself see these arguments — the fence, the approval card and the handler must agree on them.
      let args = withoutEmptyArgs(name, schema, parsed)
      // The chat's model fence — before an approval card, so the user is never asked about a call
      // that may not run anyway.
      if (ctx.scope) {
        args = ownModelForEmptyDatabase(args, schema, ctx.activeDb)
        const ignored = ignoredDatabase(name, args, schema, ctx.activeDb)
        if (ignored) throw new Error(ignored)
        const outside = await scopeRefusal(name, args, ctx.activeDb, ctx.scope, kindsForOneCall())
        if (outside) throw new Error(outside)
      }
      if (o.beforeRun) await o.beforeRun(name, args, effectOfCall(tool, name, args))
      // The policy above may have waited minutes on a human; the session may be gone by now.
      if (signal?.aborted) throw new Error('Cancelled while waiting — the call did not run.')
      const out = await tool.run(args, ctx)
      let result: string
      let image: string | undefined
      let transcript: string | undefined
      let notice: string | undefined
      let terminal: boolean | undefined
      if (typeof out === 'object' && 'terminal' in out) {
        result = out.result
        terminal = out.terminal === true
      } else if (typeof out === 'object' && 'image' in out) {
        result = out.result ?? 'Screenshot captured; see the image in the next message.'
        image = out.image
      } else if (typeof out === 'object' && 'transcript' in out) {
        result = out.result
        transcript = out.transcript
      } else if (typeof out === 'object' && 'notice' in out) {
        result = out.result
        notice = out.notice
      } else {
        result = out as string
      }
      const soft = softError(result)
      if (!soft) noteScored(ctx.scored, name, args, ctx.activeDb, result)
      // A tool name in a field the report prints (V408b): said in the answer, beside the result, in the
      // `warnings` slot every search answer already uses — the one place a model reads first.
      if (!soft && MUTATING_TOOLS.has(name)) {
        const remark = toolNamesInArgs(args, Object.keys(TOOL_BY_NAME))
        if (remark) result = withWarning(result, remark)
      }
      // A rejected call changed nothing, so it neither needs a canvas reload nor lifts the repeat
      // block — otherwise a model looping on refused edits would clear it every round.
      //
      // `mutated` follows the effects table, not MUTATING_TOOLS: that set is the CANVAS list and
      // misses writers that never touch the graph (study metadata, scenarios, results set-up). The
      // renderer invalidates its study/scenario caches on this flag, so a `model_info set` that did
      // not raise it left the Report page reading a study record from before the assistant filled
      // it in — "Not recorded for this study: functional unit, …" over a complete record (V424).
      // `graph` keeps the old meaning for the canvas: only those tools redraw it.
      //
      // A writing batch whose every item failed is refused, yet an item can fail after part of it was
      // written, so the caches are refreshed as after a write; only a real success lifts the repeat block.
      const itemsFailed = failedItems(result)
      const writes = effectOfCall(tool, name, args) !== 'read'
      const mutated = writes && (!soft || itemsFailed !== undefined)
      if (writes && !soft) repeats.clear() // the model state moved on: re-reading the same thing is legitimate again
      repeats.answered(name, argText, soft)
      return {
        ok: true,
        result,
        soft,
        itemsFailed,
        image,
        transcript,
        notice,
        ...(terminal ? { terminal } : {}),
        mutated,
        graph: mutated && MUTATING_TOOLS.has(name),
        structure: mutated && changesStructure(name, args),
        ms: Date.now() - startedAt
      }
    } catch (e) {
      const error = withUnknownFields(e instanceof Error ? e.message : String(e), argText || undefined, tool)
      // What the call was told, for the repeat guard to quote if the model sends it unchanged again.
      if (!guardRefused) repeats.answered(name, argText, error)
      // A refusal is told as one, whichever way it travelled: the model sees the same `{"error": …}`,
      // and the trace, the run bar and the counts say "rejected" instead of "failed". Nothing was
      // changed by the call that a refusal would have to report — the writes before a refusing request
      // were already not counted as `mutated` when this path said "failed".
      if (isRefusal(e))
        return {
          ok: true,
          result: JSON.stringify({ error }),
          soft: error,
          mutated: false,
          ms: Date.now() - startedAt
        }
      return { ok: false, error, ms: Date.now() - startedAt }
    }
  }

  return { ctx, repeats, run }
}
