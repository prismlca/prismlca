/**
 * The unattended interaction: a run nobody watches and nobody can answer before it ends.
 *
 * The chat assumes a person at the window — it asks with `ask_user`, shows a confirmation card before an
 * irreversible action, draws on the canvas, takes the last step back with `history`. None of that works
 * without one: a question would wait out its timeout, a card would never be clicked, and an undo would
 * reach into the global stack and take back whatever was last done anywhere in the workspace. So an
 * unattended run is not offered those tools, refuses them if it calls them anyway, and refuses every
 * irreversible action outright instead of asking.
 *
 * What the run is FOR is not decided here. Whoever starts one hands in a policy (`UnattendedPolicy`):
 * the rules that replace the chat's interaction rules in the system prompt, and the tools of its own.
 * This module only knows what "nobody is there" means for the chat's own tools.
 */
import type { Tool, ToolCtx } from './tools'
import type { RangeCheck } from './tools/groups/reviewRange'
import { unknownActions, type ToolEffect } from './tools/effects'

/** How a run meets its user: a chat with someone at the window, or nobody until it ends. */
export type Interaction = 'chat' | 'unattended'

/** What a review inside an unattended run is told was settled from outside, and how the text tags it. */
export interface ReviewFrame {
  /** One section of the dossier, written for the reviewer. */
  text: string
  /** The short name of each thing the text tags ("S1" → "Goal"), recorded with the review: the reviewer
   *  cites the tags, and what a tag named may change after the review. */
  tags: Record<string, string>
}

/**
 * A second question the reviewer answers in the same request, about something other than the model: a section at
 * the end of the dossier, and what takes its answer off the review again. The review that is recorded, its
 * findings and their ids stay the model's; `answer` goes to the builder beside it. `cut`: the reviewer's answer was
 * cut short; `reviewDone`: the review of the model was written to its end all the same.
 */
export interface ReviewAside {
  section: string
  take: (text: string, cut: boolean) => Promise<{ review: string; reviewDone: boolean; answer?: string }>
}

/**
 * What a review is told about the model from before this chat: it may be a copy of a model another chat built, or one
 * that was built and reviewed long ago. `opened`: the datasets its earlier builders opened; `whole` false when that
 * record has a hole, and then no dataset can be said to be unread. With it, the model's last review counts as the
 * previous one where this chat has run none.
 */
export interface ReviewPast {
  opened: () => Promise<{ datasets: Array<{ database: string; code: string }>; whole: boolean }>
}

/** What a caller of an unattended run hands in. */
export interface UnattendedPolicy {
  /** The rules for working without anyone to ask — they replace the chat's question and confirmation
   *  rules in the system prompt. Bullet lines, written for the model. */
  rules: string
  /** Tools of the caller's own, offered beside the chat's (the executor's tool slot). */
  tools?: Readonly<Record<string, Tool>>
  /** What a review inside the run is told was settled from outside for the model under review. Absent =
   *  nothing was; a chat never has one. */
  reviewFrame?: ReviewFrame
  /** What the model brings along from before this chat. Absent = a review knows this chat only. */
  reviewPast?: ReviewPast
  /** What the reviewer is also asked, apart from the model; null when there is nothing to ask. Absent = never. */
  reviewAside?: () => Promise<ReviewAside | null>
  /** A second look at a model whose result lies far outside the range published studies give for its kind of
   *  product (tools/groups/reviewRange.ts): null when there is none to take. Absent = never. */
  reviewReference?: (database: string) => Promise<RangeCheck | null>
  /** Asked before a review runs: what the model's builder has to look through first, or null to review now. The
   *  text is then the tool's answer, and the reviewer is not called. Absent = never. */
  beforeReview?: ToolCtx['beforeReview']
}

/**
 * The chat's tools that need a person or a window: questions, the canvas and the views, the chat title
 * (the caller names the chat), and undo/redo on the workspace-wide stack. Not offered and not run.
 */
export const UNATTENDED_OFF: ReadonlySet<string> = new Set([
  'ask_user',
  'set_chat_title',
  'jump_to_process',
  'auto_layout',
  'get_canvas',
  'clear_canvas',
  'remove_from_canvas',
  'screenshot_canvas',
  'calculate_in_canvas',
  'setup_results',
  'canvas_view',
  'history',
  'undo',
  'redo'
])

/** The answer to an irreversible call in an unattended run: nobody can confirm it, so it does not run. */
export const UNATTENDED_IRREVERSIBLE =
  'Not run: this action cannot be undone, and nobody can confirm it during an unattended run. ' +
  'Leave it out and finish without it; if the result depends on it, say so when you finish.'

/** Throws the refusal for an irreversible action; every other effect passes. An action the tool does not have
 * also rates irreversible (the effects table fails closed), and then the refusal names it: "cannot be undone"
 * sent a worker after the wrong cause on a call that only misspelt "set". */
export function refuseIrreversible(effect: ToolEffect, tool?: string, args?: Record<string, unknown>): void {
  if (effect !== 'irreversible') return
  const bad = tool ? unknownActions(tool, args) : null
  if (bad) {
    // A parameter written as the action ("add_limitations" both as action and as the list to append) is the
    // usual slip. Without this sentence a model swapped the appending parameter for the replacing one.
    const asParam = bad.unknown.filter((a) => args && Object.hasOwn(args, a))
    throw new Error(
      `Not run: ${tool} has no action ${bad.unknown.map((a) => `"${a}"`).join(', ')}. ` +
        `Its actions are ${bad.known.map((a) => `"${a}"`).join(', ')}. ` +
        (asParam.length
          ? `${asParam.map((a) => `"${a}"`).join(', ')} is one of its parameters, not an action: change only ` +
            `"action" to one of those, and leave ${asParam.map((a) => `"${a}"`).join(', ')} and every other ` +
            'argument exactly as you sent them.'
          : 'Send the call again with one of them.')
    )
  }
  throw new Error(UNATTENDED_IRREVERSIBLE)
}
