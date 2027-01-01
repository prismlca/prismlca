/**
 * The rules a batch worker runs under, and the policy an unattended turn of a batch run is handed
 * (ai/unattended.ts): they replace the chat's question and confirmation rules in the system prompt, and
 * bring the `orchestration` tool (tool.ts). The chat never sees either: only the scheduler passes them, and
 * only while the mode is switched on.
 *
 * Text a model reads, so English, and tested on a model before it changed (with the case where a rule
 * would be wrong). A rule names only actions the tool can do: one it refuses sends the worker on a detour.
 */
import type { UnattendedPolicy } from '../ai/unattended'
import { getSettings } from '../settings'
import { copiedTextsFirst } from './copiedTexts'
import { EntryObjections } from './entryObjections'
import { reviewFrame } from './reviewFrame'
import { photoSection, type PhotoSeen } from './reviewPhoto'
import { rangeCheck } from './reviewReference'
import { tasks, type Briefing, type Profile } from './runRecords'
import { orchestrationTool, type ToolDeps } from './tool'

const RULES = `- **Unattended run.** Nobody answers during this run: there is no ask_user, no confirmation card,
  and no one reads your text before the run ends. Never stop to ask or to wait for approval.
- **Where a value or a choice comes from, in this order:** the fixed rules and the profile's method
  settings (binding); the product's own data; the profile's defaults; the knowledge base (most specific
  entry first); a documented assumption of yours; a decision need. Take the first that settles it: a
  product fact beats a default, never a fixed rule or a method setting.
- **Never make the product look complete.** A mass, a composition or a material you do not have is
  not zero and not invented: estimate it with \`orchestration\` action \`assume\` and a basis you can name
  (a typical value for this kind of product, a similar product, a calculation from the data you have),
  and keep building. Raise \`need_decision\` only for a choice no such basis settles (the data contradicts
  itself, or it fits products that would be modelled very differently) and that moves the result
  noticeably; then model everything that does not depend on it. "deferred" with a reason is a valid
  result; a model built on made-up data is not.
`

// The unattended rule above says never to stop and wait: a worker that has to report its product in the wrong
// family reads that as "build it anyway" unless it is told the report is this product's result.
const FAMILY = `- **First: is the product of its family's kind?** The briefing's <family_check> says what to compare it
  with. A product that plainly belongs to another family of the portfolio, or to none, you report with
  \`orchestration\` action \`wrong_family\` before you build anything: that is not stopping to ask, it is this
  product's result in this run, and a person moves it.
`

const SHARE = `- **Share what the other products will need.** A decision that holds beyond this product (a material, a
  typical share, a transport route, a dataset choice) goes into the knowledge base with
  \`knowledge_write\`, so the next product does not settle it again, or differently. \`apply\` every entry
  you rely on. A fact about this product alone is an assumption, not an entry. An entry
  that only does not fit this product is not wrong: leave it and record what holds here with \`assume\`.
  Correct an entry (\`knowledge_replace\`) when it is wrong for the products it is for.
`

const READ_ONLY_RULE = `- **The knowledge base is read only in this run.** Search it and \`apply\` entries as usual, but write,
  correct and claim nothing: an entry that looks wrong is answered "unclear" in finish, with the reason.
`

const ONLY = (
  read: boolean
): string => `- **This model only, and forward only.** You cannot create, copy or change other models${
  read ? '; the released models of your family you read with `precedents`' : ''
}. There is no undo in this run: a step that was wrong is corrected by the next one.
- **End with \`orchestration\` action \`finish\`**, exactly once: the run ends with that call.`

/** The rules of one attempt: the family check only where the worker may report the product's family,
 *  knowledge sharing only where the profile allows the knowledge base, and not in a knowledge re-check, which
 *  only reads it; the released models only where the profile shares them. */
export function batchRules(
  deps: Pick<ToolDeps, 'knowledge' | 'sharePrecedents' | 'recheck' | 'wrongFamily'>
): string {
  const [unattended, rest] = splitAfterFirstRule(RULES)
  const knowledge = deps.recheck ? READ_ONLY_RULE : deps.knowledge ? SHARE : ''
  return unattended + (deps.wrongFamily ? FAMILY : '') + rest + knowledge + ONLY(deps.sharePrecedents)
}

/** The unattended rule, and the rules after it: the family check follows the rule it makes an exception to. */
function splitAfterFirstRule(rules: string): [string, string] {
  const next = rules.indexOf('\n- **', 1) + 1
  return [rules.slice(0, next), rules.slice(next)]
}

/**
 * The policy of one attempt: the rules, the tool bound to that attempt's records, what its reviews are told
 * the run's profile settled for every product, their second look at a model far off its family's
 * literature range (reviewReference.ts), and what a copied model's worker reads through before its first review
 * (copiedTexts.ts). A work order hands in no profile: it changes a model that may have
 * been built under an earlier one, and is to leave alone what it was not sent for — a reviewer told to hold
 * today's settings against that model would send the worker after the rest. Its reviews are told the settings the
 * model was built under instead (`builtUnder`): without any, the reviewer takes them for this model's own choices, and
 * the goal, word for word the same in every model, was the gravest finding of nearly every work order. Where no
 * settings are on record either, they still hear of the photo.
 *
 * Every review also knows what was read and reviewed before this chat (`reviewPast`).
 *
 * `photo`: the worker sees a photo of the product, which its reviewer does not and has to know (reviewPhoto.ts).
 *
 * A pilot's reviews are also asked about the knowledge entries it wrote (`pilot`; entryObjections.ts).
 */
export function batchPolicy(
  deps: ToolDeps,
  profile: Profile | null,
  pilot = false,
  builtUnder: Briefing['built_under'] = null,
  photo?: PhotoSeen
): UnattendedPolicy {
  const frame = profile
    ? reviewFrame(profile, deps.rules.rules, photo)
    : builtUnder
      ? reviewFrame(builtUnder.profile, builtUnder.rules, photo)
      : photo
        ? { text: photoSection(photo), tags: {} }
        : null
  const objections =
    profile && frame && pilot && deps.knowledge && !deps.recheck
      ? new EntryObjections(deps.api, deps, frame.tags)
      : undefined
  return {
    rules: batchRules(deps),
    tools: { orchestration: orchestrationTool({ ...deps, objections }) },
    beforeReview: copiedTextsFirst(deps.api, deps.taskId),
    ...(objections ? { reviewAside: () => objections.aside() } : {}),
    reviewPast: { opened: () => tasks.openedBefore(deps.api, deps.taskId) },
    ...(frame ? { reviewFrame: frame } : {}),
    ...(profile
      ? {
          reviewReference: rangeCheck(
            deps.api,
            deps.taskId,
            profile.methods?.[0] ?? null,
            // Reading up on the studies needs web search, in the profile and in Settings, like the worker's own.
            profile.web_research === true && getSettings().webSearchEnabled
          )
        }
      : {})
  }
}
