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
import type { Tool } from './tools'
import type { ToolEffect } from './tools/effects'

/** How a run meets its user: a chat with someone at the window, or nobody until it ends. */
export type Interaction = 'chat' | 'unattended'

/** What a caller of an unattended run hands in. */
export interface UnattendedPolicy {
  /** The rules for working without anyone to ask — they replace the chat's question and confirmation
   *  rules in the system prompt. Bullet lines, written for the model. */
  rules: string
  /** Tools of the caller's own, offered beside the chat's (the executor's tool slot). */
  tools?: Readonly<Record<string, Tool>>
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

/** Throws the refusal for an irreversible action; every other effect passes. */
export function refuseIrreversible(effect: ToolEffect): void {
  if (effect === 'irreversible') throw new Error(UNATTENDED_IRREVERSIBLE)
}
