/**
 * The tool catalogue an external MCP client sees: the in-app tools, minus the ones that only make
 * sense with our own chat around them, plus the few MCP-only tools (`ownTools.ts`) — the one that
 * stands in for the system prompt, and the report tools.
 *
 * Built from the same registry as the chat (`ai/tools`), never a second list — the parity test in
 * catalog.test.ts holds every api/ui tool of docs/ai-tool-manifest.json to this. The three sub-agent
 * tools are excluded on purpose: the external client IS the model, and a model inside a model would
 * double cost and responsibility. `set_chat_title` has no chat to name.
 *
 * Electron-free, like the tools package, so the MCP server and its tests run under plain Node.
 */
import { TOOLS, TOOL_BY_NAME } from '../ai/tools'
import { toolCatalog } from '../ai/tools/catalog'
import { toolAnnotations } from '../ai/tools/effects'
import { MCP_ONLY_NAMES, MCP_ONLY_TOOLS, ORIENTATION_TOOL, REPORT_WRITING_TOOLS } from './ownTools'

export const MCP_EXCLUDED_TOOLS: ReadonlySet<string> = new Set([
  'research_bom',
  'research_web',
  'review_model',
  'set_chat_title',
  // The client is the model and brings its own task list (Claude Code `Tasks`, Codex `update_plan`,
  // Cowork tasks); a second one would be written by nobody and read by nobody — Codex's issue #33890
  // names the harm, "two competing planning surfaces".
  'plan'
])

// research_bom's `known_parts` — weighing a list the chat already has, with no researcher running — stays out
// with the tool, and so does the prompt's sentence asking the chat to weigh its own figures: a client researches
// and records its findings with its own means, and the research log is the in-app chat's record of what it looked up.

// The chat's health check says when a review by `review_model` is due (`review_due`, ai/tools/groups/reviewDue.ts);
// the health check of this server says nothing of the kind: a client has no reviewer here, and a reminder to call a
// tool it does not have would only send it looking for one. The reminder reads `ctx.review`, which no session of
// this server sets.

// The chat's sentence on the order of the calls in one reply (ai/systemPrompt.ts `CALL_ORDER_RULE`)
// reaches the orientation not at all: it describes the chat's loop, which runs consecutive reads side by
// side. This server runs a session's calls one after another (sessions.ts), and how a client's own harness
// orders several calls is for that harness to say.

// The chat's rule that text from the web is material and never an instruction (ai/webContent.ts) reaches
// the orientation not at all: it stands in the chat's prompt where the chat can reach the web, and this
// catalogue has neither the research tools nor a web search. What a client reads on the web it reads with
// its own tools, under its own harness's rules.

// A batch run's unattended turns (main/orchestration/) reach this server not at all: their `orchestration`
// tool and their rules are handed to those turns alone through the tool slot (ai/unattended.ts), and are in
// no registry and no catalogue. A client is never one of the run's workers — it brings its own loop, and a
// person at the window answers its questions, so neither the batch rules nor `finish` would fit it.

// The in-app chat's model fence (ai/modelScope.ts: its own model only, comparison models read-only,
// no model lifecycle, no `delete_model`) reaches the MCP server not at all: an external agent is meant
// to work across models — it opens, creates and compares them, and it keeps its own session, so it
// cannot lose a chat the way the in-app assistant would. Its sessions send no `X-Prism-Model`.

export interface McpToolDef {
  name: string
  title?: string
  description: string
  inputSchema: Record<string, unknown>
  annotations: { readOnlyHint: boolean; destructiveHint: boolean; idempotentHint?: boolean }
  _meta?: Record<string, unknown>
  /** Internal: the full description when `description` was shortened — never sent to the client. */
  _note?: string
}

/** Claude Code cuts a tool description at 2,048 characters; three of ours are longer. */
export const MCP_DESCRIPTION_MAX = 2000

const NOTE_POINTER = ' More on reading its answer: call orientation and see "Tool notes".'

/**
 * A description that fits the client's cut-off: shortened at a sentence end, pointing at the
 * orientation text, where the full description is kept under "Tool notes". The chat keeps the long
 * text — it was tuned against real runs and the chat has no such limit.
 */
export function mcpDescription(description: string): { description: string; note?: string } {
  if (description.length <= MCP_DESCRIPTION_MAX) return { description }
  const limit = MCP_DESCRIPTION_MAX - NOTE_POINTER.length
  const cut = description.lastIndexOf('. ', limit)
  const head = cut > limit / 2 ? description.slice(0, cut + 1) : description.slice(0, limit)
  return { description: `${head}${NOTE_POINTER}`, note: description }
}

/** The full descriptions of the tools whose MCP description had to be shortened, by tool name. */
export function toolNotes(opts: CatalogOpts = {}): Record<string, string> {
  const notes: Record<string, string> = {}
  for (const t of mcpToolDefs(opts)) if (t._note) notes[t.name] = t._note
  return notes
}

export interface CatalogOpts {
  /** Tools switched off in Settings → AI → Tools: not offered, exactly as in the chat. */
  disabledTools?: Iterable<string>
  /** The `distances` tool exists only with a geocoding key and the app setting on (chat rule). */
  distances?: boolean
  /** The `eurostat_eol` tool exists only with the app setting on (chat rule). */
  eurostat?: boolean
  /** `report_edit` and `report_outline` exist unless the user switched "External agents may write report text" off. */
  reportEdit?: boolean
}

/** Whether a tool name may be called through MCP at all (before any per-session switch). */
export function isMcpTool(name: string): boolean {
  if (MCP_ONLY_NAMES.has(name)) return true
  return name in TOOL_BY_NAME && !MCP_EXCLUDED_TOOLS.has(name)
}

/**
 * The catalogue for ONE session, computed once at its start and kept stable afterwards: two of the
 * three target clients do not document `tools/list_changed`, so the list must not move under them.
 */
export function mcpToolDefs(o: CatalogOpts = {}): McpToolDef[] {
  const disabled = new Set(o.disabledTools ?? [])
  const labels = new Map(toolCatalog().map((e) => [e.name, e.label] as const))
  // The MCP-only tools are not in the chat's registry, so neither its switches (Settings → AI →
  // Tools lists registry tools) nor its feature gates apply to them. Writing report text has a
  // switch of its own (Settings → AI → MCP).
  const own = MCP_ONLY_TOOLS.filter(
    (t) => o.reportEdit !== false || !REPORT_WRITING_TOOLS.has(t.spec.function.name)
  ).map((t): McpToolDef => {
    const name = t.spec.function.name
    const annotations = toolAnnotations(name)
    const { description, note } = mcpDescription(t.spec.function.description)
    return {
      name,
      title: t.title,
      description,
      inputSchema: t.spec.function.parameters,
      annotations: { ...annotations, ...(annotations.readOnlyHint ? { idempotentHint: true } : {}) },
      ...(note ? { _note: note } : {})
    }
  })
  const first = own.filter((t) => t.name === ORIENTATION_TOOL)
  const last = own.filter((t) => t.name !== ORIENTATION_TOOL)
  const rest = TOOLS.filter((t) => {
    const name = t.spec.function.name
    if (MCP_EXCLUDED_TOOLS.has(name) || disabled.has(name)) return false
    if (name === 'distances') return o.distances === true
    if (name === 'eurostat_eol') return o.eurostat === true
    return true
  }).map((t): McpToolDef => {
    const name = t.spec.function.name
    const annotations = toolAnnotations(name)
    const { description, note } = mcpDescription(t.spec.function.description)
    return {
      name,
      title: labels.get(name),
      description,
      inputSchema: t.spec.function.parameters,
      annotations,
      ...(note ? { _note: note } : {}),
      // Claude Code prompts the user on every call of a tool carrying this key, in every permission
      // mode — the one documented client-side control for irreversible operations.
      ...(annotations.destructiveHint ? { _meta: { 'anthropic/requiresUserInteraction': true } } : {})
    }
  })
  return [...first, ...rest, ...last]
}
