/**
 * The tools only an external MCP client gets — the in-app chat never sees them, and they are not in
 * the chat's registry (`ai/tools`).
 *
 * Two reasons a tool lives here instead of there:
 *
 * - `orientation` is what the system prompt is to the chat: an external client has no prompt of ours,
 *   so it calls a tool to get the rules. The session answers it itself, from its own state.
 * - The report tools (`report_read`, `report_edit`, `report_outline`) serve
 *   work the chat does not do. Inside the app a report is written by the Report page's own writer, with a gate and a
 *   second reader around it; the chat is told to send the user there. An external agent is that
 *   writer's counterpart from outside, and it needs the chapters, their placeholders and their tables
 *   to be any use. Offering the same tools to the chat would add a second, unguarded way to do what
 *   the page already does — and one more tool to choose from on every turn of every chat, at a
 *   registry that is at its ceiling because tool selection degrades with the count
 *   (`ai/tools.test.ts`). So they do not count against that ceiling; `ownTools.test.ts` holds this
 *   list to its own, much smaller one.
 *
 * Each tool has the shape of a registry tool, so the session runs it through the same executor —
 * argument schema, repeat guard, refusals — and the effects table (`ai/tools/effects.ts`) classifies
 * it like any other.
 */
import type { Tool } from '../ai/tools'
import { REPORT_EDIT_TOOL, reportEditTool } from './reportEdit'
import { REPORT_OUTLINE_TOOL, reportOutlineTool } from './reportOutline'
import { reportReadTool } from './reportRead'

export interface McpOnlyTool {
  spec: Tool['spec']
  /** The name a client shows in its tool list. */
  title: string
  /** Absent for a tool the session answers itself (`orientation`). */
  run?: Tool['run']
  repeatable?: boolean
}

/** The MCP-only bootstrap tool — what the system prompt is to the in-app chat. */
export const ORIENTATION_TOOL = 'orientation'

export const ORIENTATION_DESCRIPTION =
  'CALL THIS FIRST, before any other PrismLCA tool. Returns what PrismLCA is, the model this session ' +
  'works on with its study scope (goal, functional unit, boundaries), the background databases ' +
  'released to you, the skills you can load with get_skill, and the modelling rules the in-app ' +
  'assistant follows (sign conventions, method choice, units, what is undoable). Without it you ' +
  'will model against conventions you do not know. Cheap and read-only; call it again after ' +
  'switching models.'

const orientation: McpOnlyTool = {
  spec: {
    type: 'function',
    function: {
      name: ORIENTATION_TOOL,
      description: ORIENTATION_DESCRIPTION,
      parameters: { type: 'object', properties: {}, additionalProperties: false }
    }
  },
  title: 'Orientation'
}

/** How many MCP-only tools the report feature may have in all (reading, changing text, outline). */
export const REPORT_TOOLS_MAX = 3

/** The report feature's own tools, in catalogue order. */
export const MCP_REPORT_TOOLS: readonly McpOnlyTool[] = [
  { ...reportReadTool, title: 'Read reports' },
  { ...reportEditTool, title: 'Edit report chapters' },
  { ...reportOutlineTool, title: 'Change a report’s outline' }
]

/**
 * The report tools that change a report — chapter text and outline. They exist while the user's
 * switch "External agents may write report text" (Settings → AI → MCP) is on; reading does not
 * depend on it.
 */
export const REPORT_WRITING_TOOLS: ReadonlySet<string> = new Set([REPORT_EDIT_TOOL, REPORT_OUTLINE_TOOL])

/** Every MCP-only tool; `orientation` first, because a client lists it first. */
export const MCP_ONLY_TOOLS: readonly McpOnlyTool[] = [orientation, ...MCP_REPORT_TOOLS]

export const MCP_ONLY_NAMES: ReadonlySet<string> = new Set(MCP_ONLY_TOOLS.map((t) => t.spec.function.name))

/** The MCP-only tools the executor runs, by name — everything but what the session answers itself. */
export const MCP_ONLY_RUNNABLE: Readonly<Record<string, Tool>> = Object.fromEntries(
  MCP_ONLY_TOOLS.filter((t): t is McpOnlyTool & { run: Tool['run'] } => !!t.run).map((t) => [
    t.spec.function.name,
    { spec: t.spec, run: t.run, ...(t.repeatable ? { repeatable: true } : {}) } satisfies Tool
  ])
)
