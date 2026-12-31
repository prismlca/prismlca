/**
 * The `orchestration` tool: what a batch worker has besides the chat's tools — the knowledge base to
 * search, write and correct, claims and precedents (consistencyActions.ts), the fixed rules to read again,
 * its assumptions and decision needs to record, and `finish`, the call that ends its attempt. Offered only to an unattended turn of a batch run, through the tool slot
 * (batchPolicy.ts): no catalogue entry, nothing for an MCP client, nothing in the chat.
 *
 * One tool, one action per call; each action checks what it needs and answers with what to do instead
 * of loosening the schema. Bound to one attempt: every record it writes names that attempt, so a late
 * call of a stopped attempt cannot land on the next one (the backend refuses writes to an ended attempt).
 */
import type { Tool, ToolCtx } from '../ai/tools'
import { CoreError, type Transport } from './coreCalls'
import { renderAssumption } from './assumptions'
import { consistencyAction } from './consistencyActions'
import { doubtData } from './productDoubts'
import { CONCERN_RESULTS, type CopiedConcerns } from './copiedConcerns'
import type { EntryObjections } from './entryObjections'
import { KnowledgeShown, answerRoom, type ShownEntry } from './knowledgeShown'
import { attempts, tasks, type Briefing } from './runRecords'
import { RECHECK_RESULTS } from './workOrderBriefing'
import type { WrongFamilyAnswer } from './wrongFamily'

export interface ToolDeps {
  /** The run's own records, with the reservation token (workerHost.ts). */
  api: Transport
  taskId: string
  attemptId: string
  rules: Briefing['rules']
  family: string | null
  /** Whether the profile allows the knowledge base as a source (allowed_sources). */
  knowledge: boolean
  /** Whether the profile shows a product's model to the worker of another (share_precedents). */
  sharePrecedents: boolean
  /** discard_copy, offered while the model is a copy of a released model (discardCopy.ts); absent otherwise. */
  discardCopy?: (reason: string) => Promise<string>
  /** What the attempt has read of the knowledge base, its briefing included (knowledgeShown.ts): what a write
   *  sends, and what the publish records. Without one, the tool starts from nothing read. */
  shown?: KnowledgeShown
  /** A knowledge re-check (work order of origin "knowledge"): the entries its start handed this attempt. The
   *  knowledge base is read only for it, and its finish answers each entry. */
  recheck?: ShownEntry[] | null
  /** What the reviews said against the entries this pilot wrote (entryObjections.ts); absent for a worker whose
   *  reviews do not read them. */
  objections?: EntryObjections
  /** The concerns about the model this one was copied from, to answer in finish (copiedConcerns.ts); absent for a
   *  model that is no copy. */
  copiedConcerns?: CopiedConcerns
  /** The briefing hands entries to answer in finish without closing the knowledge base (revisionBriefing.ts). */
  answersEntries?: boolean
  /** Told when the worker wrote or corrected an entry: which families it concerns is sorted then (knowledgeSorting.ts). */
  wroteEntry?: () => void
  /** wrong_family, offered while the worker may report its product's family (wrongFamily.ts); absent otherwise. */
  wrongFamily?: (family: string, reason: string) => Promise<WrongFamilyAnswer>
}

/** What a re-check worker is told when it tries to write; the backend says the same (worker_knowledge.py). */
export const READ_ONLY =
  'This run checks models against the knowledge base and changes nothing in it. If an entry you were handed ' +
  'looks wrong, or contradicts another, answer it as "unclear" in finish with the reason, and name in ' +
  'conflicts_with what it contradicts: a person reads it there.'
const WRITES: ReadonlySet<string> = new Set(['knowledge_write', 'knowledge_replace', 'claim'])

const ACTIONS = [
  'knowledge_search',
  'apply',
  'knowledge_write',
  'knowledge_replace',
  'claim',
  'precedents',
  'rules',
  'assume',
  'need_decision',
  'doubt_data',
  'discard_copy',
  'wrong_family',
  'finish'
] as const
const READS: ReadonlySet<string> = new Set(['knowledge_search', 'rules', 'precedents'])
type Action = (typeof ACTIONS)[number]
const STATUSES = ['done', 'deferred', 'waiting'] as const

export const ORCHESTRATION_DESCRIPTION = `orchestration — the batch's shared memory and your way to finish. Only in orchestrated runs.

Before you settle a value or a method choice that the product data, the profile and the fixed rules
do not settle, search the knowledge base: other products of this batch may have decided it already.

What you settle is recorded one of two ways, by who needs it:
- assume: a fact about THIS product (its recipe shares, its pack mass). Written into your model as a
  marked block in a comment or a parameter's description; no other product sees it.
- knowledge_write: a decision other products of this batch will need too. Stored in the knowledge base,
  not in your model, and valid at once: your family's workers read it, and those of every other family
  it can concern.
apply records neither: it notes that your model follows an entry that is already in the base.

Actions:
- knowledge_search {query, family?}: entries that apply, most specific first. Read the scope: an entry
  for "shampoo" does not apply to conditioner unless it says so. used_by, on every entry you are shown,
  is how far it reaches: "3 of 400 products" means the models of 3 other products use it, of the 400 it
  may concern. written_in names the family it was written in when that is not yours.
- apply {id, version, how?}: your model uses this entry, at the version you read. Call it for every entry
  you rely on: if the entry is corrected later, your model is named for review.
- knowledge_write {topic, statement, basis, estimated, key?, value?, unit?, low?, high?, scope?,
  distinct_from?}: share a decision other products of this batch will need too (a material, a typical
  share, a transport route, a dataset choice); your model uses it. Which other
  families it concerns is sorted out for you: name none, and write topic and statement so that a
  worker of another family can tell what they settle. scope is {material?, process?, region?, period?},
  only where the entry holds for less than that says. A number needs key
  (the quantity, e.g. "composition.water_fraction") and unit. estimated: true for an estimate, false
  when a source states it. If the base already answers the question, it refuses and names the
  entry: apply that one, or replace it. If yours is a different matter, write it again with
  distinct_from: [the ids it named]. It also refuses while entries of this scope stand that have not
  been shown to you at their current version, and shows them: read them, then send the write again.
- knowledge_replace {id, version, reason, ...the fields that change}: correct an entry that is wrong for
  the products it is for, naming the version you read, with what shows it in reason. An entry that only
  does not fit THIS product is not wrong: leave it, and record what holds here with assume (or, when
  other products need it too, write it as an entry of its own with distinct_from). A correction
  sends every other model that uses the entry back to a person for review: published and accepted ones
  at once, ones still being built when they are published. That needs nothing from you, but weigh it
  with used_by: the more models rest on the entry, the surer you have to be that it is wrong, and the
  more a wrong one matters. An entry you are sure is wrong is corrected, however many use it. One you
  wrote yourself you can correct at any time. Another worker's is refused like a write while its
  scope holds entries not shown to you, this one included: read them in the refusal, then send the call
  again.
- claim {topic, scope?}: before you research a question the whole family will need. "yours": research
  it and write the entry. "held": another product is on it — build everything else first, then
  knowledge_search for its answer before you finish. "settled": the entry exists; apply it.
- precedents {query?, database?}: the released models of your family (pilots a person released,
  accepted models) with their assumptions and the entries they used; with database, how that one is
  built. Examples to learn from, not templates: this product's own data wins.
- rules: the fixed rules again, with their ids.
- assume {target, statement, value?, unit?, low?, high?, range_basis?, basis, knowledge_id?, adapts?, drop?}: an
  assumption for THIS product, also where it departs from an entry that holds for the others. knowledge_id names an entry
  the assumption rests on, never one it departs from: naming it records that your model uses it. It
  is written into the model as a marked block in the comment of the exchange or process, or in the
  description of the parameter — you do not write it there yourself, and editing that comment or
  description keeps the block. low and high: the plausible range of value for this product, in its unit,
  as far as you can give a reason for both bounds (the product data, a source, similar products), and
  range_basis says in a few words what that reason is; the range need not be symmetric. Leave all three out
  when there is no such reason, and for a choice without a number. Record one quantity per call: a recipe
  of several shares is one assumption for each. target is {kind: "exchange", database, code, exchange: <the exchange's
  uid>}, {kind: "process", database, code} or {kind: "parameter", database, name}. Record it after the
  exchange, process or parameter exists. To change an assumption — yours or one your model inherited —
  name its marker: adapts: "<marker>" records it again (new wording or value; the old block goes;
  without target it stays where it was), and adapts with drop: true and statement = why removes it, if
  it does not apply. If your model started as a copy, the assumptions it inherited carry the original's
  markers: check each for this product, one assume call each (several in one round are fine).
- need_decision {question, affects, consequence, options?, info_needed, same_as?, distinct_from?}: a choice
  no basis settles (the data contradicts itself, or it fits products that would be modelled very
  differently), AND that moves the result noticeably. Not for what the profile already decides, and not for
  a value you can estimate from a typical value, a similar product or a calculation: record that with
  \`assume\` and go on, even when it matters. If another product of your family already waits for a
  similar decision, the call is refused with it: same_as: "<its id>" joins it (one answer settles both),
  distinct_from: ["<its id>"] asks yours as a different choice. A decision need is answered only after
  this run: go on with everything that does not depend on it, then finish with status "waiting".
- doubt_data {field, likely, reason}: a value delivered for this product is wrong, as its other data show (a
  volume the gross weight cannot hold, a count that contradicts the name). field: its name in <product>, e.g.
  "volume"; likely: the value you take for right, with its unit; reason: what shows it. This changes no
  data and answers nothing: a person checks it and has the product list corrected. So it always comes with
  a second call: assume where the other data settle the value (model with that one), need_decision where
  they do not. An assumption or an answer alone leaves the wrong value in the list, and results per litre
  or kg wrong. Not for a missing value, and not for one you would only like confirmed.
- discard_copy {reason}: only when your model started as a copy (<start kind="copy"> in the briefing)
  and more than half of its background inputs would have to be replaced by datasets for something else
  for THIS product, not just given other amounts. The copy is emptied, its inherited assumptions are
  dropped with your reason, and you build the model new with the copied model to read. reason: which
  inputs would have to be replaced and why; a person reads it. If the product is not of its family's kind
  at all, call wrong_family instead.
- wrong_family {family, reason}: when the product plainly is not of its family's kind (<family_check> in
  the briefing): another family of this portfolio fits it, or none does. Call it before you build
  anything. family: the family it belongs to, or "none". The run deletes this model and ends this
  attempt; a person decides where the product belongs, and it is built there. reason: what the product
  is and why it does not belong; a person reads it.
- finish {status, summary, self_score, concerns, copied_concerns?, open_points?, knowledge?, kept_entries?}: exactly
  once, at the end; the run ends with this call. status: "done" (model complete), "deferred" (it cannot be modelled responsibly
  yet — say why), or "waiting" (a decision need is open). self_score: 0–100, how far you would trust this
  model in a customer report. concerns: a list of what the person who decides on this model has to know about
  THIS product before accepting it, because it may make the result wrong or misleading and they would not
  expect it: product data that contradict each other and leave open which is right, a result that does not
  fit the product's siblings, a dataset that fits badly. One sentence of at most 25 words each, at most 4.
  A delivered value that is wrong is not one: report it with doubt_data before you finish, and do not repeat
  it here. Leave out what holds for any model built from a product list: that a recipe, material, mass, origin
  or energy figure is estimated, undeclared or still to be confirmed, and how far it moves the result; the
  assumptions show that. Often there is nothing: then send an empty list. copied_concerns: only when the briefing
  has <copied_concerns> — one answer for each, and one that holds belongs in concerns, whatever kind it is. knowledge: only when the briefing hands you entries
  to answer (<work_order> or <changed_entries>) — one answer for each. kept_entries: [{id, reason}], only when a
  review said an entry you wrote breaks a setting and you left it as it is: why.`

const text = (v: unknown): string => (typeof v === 'string' ? v.trim() : '')

/** At most this many concerns in a finish; the schema refuses more, so the worker picks which ones matter. */
const MAX_CONCERNS = 4

/** The concerns of a finish: a missing list is an empty one, a blank sentence is none. */
const sentences = (v: unknown): string[] =>
  Array.isArray(v)
    ? v
        .map((s) => text(s).slice(0, 500))
        .filter(Boolean)
        .slice(0, MAX_CONCERNS)
    : []
const asJson = (v: unknown): string => JSON.stringify(v)

function rulesText(rules: Briefing['rules']): string {
  const own = rules.rules
    .map((r) => (typeof r === 'string' ? r : `${r.id ? `${r.id}: ` : ''}${r.text ?? ''}`))
    .filter(Boolean)
  const skills = rules.skills.map(
    (s) => `Skill "${s.name}" (${s.id}), binding — its text is in the briefing.`
  )
  if (!own.length && !skills.length) return 'This batch has no fixed rules beyond the profile.'
  return [...own, ...skills].join('\n')
}

/** What an answer says its entry contradicts; the backend checks the names (knowledge_conflicts.py). A model that
 *  sends one name on its own means a list of one. */
function named(raw: unknown): { conflicts_with?: string[] } {
  const names = (Array.isArray(raw) ? raw : [raw]).map((n) => text(n).slice(0, 200)).filter(Boolean)
  return names.length ? { conflicts_with: names.slice(0, 10) } : {}
}

/** A re-check's answers as the finish sends them; what is not one is left out, and the backend names what is
 *  missing. */
function answers(raw: unknown): Array<Record<string, unknown>> {
  if (!Array.isArray(raw)) return []
  return raw
    .filter((a): a is Record<string, unknown> => !!a && typeof a === 'object')
    .map((a) => ({
      id: text(a.id).toUpperCase(),
      version: Number(a.version),
      result: text(a.result),
      reason: text(a.reason).slice(0, 1000),
      ...named(a.conflicts_with)
    }))
    .filter(
      (a) =>
        a.id &&
        Number.isInteger(a.version) &&
        a.version >= 1 &&
        (RECHECK_RESULTS as readonly string[]).includes(a.result)
    )
    .slice(0, 500)
}

export function orchestrationTool(deps: ToolDeps): Tool {
  const shown = deps.shown ?? new KnowledgeShown()
  const run = async (
    args: Record<string, unknown>,
    ctx: ToolCtx
  ): Promise<string | { result: string; terminal: true }> => {
    const action = text(args?.action) as Action
    switch (action) {
      case 'knowledge_search': {
        const query = text(args.query)
        if (!deps.knowledge)
          return 'The processing profile does not allow the knowledge base as a source: settle it from the allowed sources, the profile and the rules, and record an estimate with assume.'
        if (!query)
          return 'knowledge_search needs a query: the value or choice you are about to settle, in a few words.'
        shown.dropped(ctx.unreadRounds)
        const entries = await tasks.knowledge(deps.api, deps.taskId, query, text(args.family) || undefined)
        const answer = asJson(
          entries.length
            ? { entries }
            : {
                entries: [],
                note: 'No entry applies. Settle it from the data, the profile and the rules; record an estimate with assume.'
              }
        )
        shown.heard(answer, ctx.round, ctx.conversationChars)
        return answer
      }
      case 'apply':
      case 'knowledge_write':
      case 'knowledge_replace':
      case 'claim':
      case 'precedents': {
        if (deps.recheck && WRITES.has(action)) return READ_ONLY
        shown.dropped(ctx.unreadRounds)
        const answer = await consistencyAction(action, args, deps, {
          shown: shown.read(ctx.round),
          room: answerRoom(ctx.conversationChars)
        })
        if (answer === null) return `action is one of ${ACTIONS.join(', ')}.`
        shown.heard(answer, ctx.round, ctx.conversationChars)
        return answer
      }
      case 'rules':
        return rulesText(deps.rules)
      case 'assume':
        return asJson(await renderAssumption(args, deps, ctx))
      case 'need_decision': {
        const question = text(args.question)
        if (!question) return 'need_decision needs the question, as one sentence a person can answer.'
        const options = Array.isArray(args.options) ? args.options.map(String).slice(0, 10) : []
        const distinct = Array.isArray(args.distinct_from) ? args.distinct_from.map(String).slice(0, 10) : []
        let need: { id: string; group_id?: string }
        try {
          need = await attempts.needDecision(deps.api, deps.attemptId, {
            question,
            affects: text(args.affects),
            consequence: text(args.consequence),
            options,
            info_needed: text(args.info_needed),
            same_as: text(args.same_as) || null,
            distinct_from: distinct
          })
        } catch (e) {
          // A similar need of the family, or a same_as that names none: the backend's sentence says what to do.
          if (e instanceof CoreError && (e.code === 'decision_similar' || e.code === 'decision_invalid'))
            return e.message
          throw e
        }
        const joined = need.group_id && need.group_id !== need.id ? ` with ${need.group_id}` : ''
        return (
          `Recorded as ${need.id}${joined}. Go on with everything that does not depend on it, then finish with ` +
          'status "waiting".'
        )
      }
      case 'doubt_data':
        return doubtData(args, deps)
      case 'discard_copy': {
        if (!deps.discardCopy) return 'Your model did not start as a copy: there is no copy to discard.'
        const reason = text(args.reason)
        if (!reason) return 'discard_copy needs the reason: which inputs would have to be replaced and why.'
        return deps.discardCopy(reason)
      }
      case 'wrong_family': {
        if (!deps.wrongFamily)
          return 'wrong_family is not offered for this task: build the product in the family it has.'
        const reason = text(args.reason)
        if (!reason) return 'wrong_family needs the reason: what the product is, and why it does not belong.'
        return deps.wrongFamily(text(args.family), reason)
      }
      case 'finish': {
        const status = text(args.status)
        if (!(STATUSES as readonly string[]).includes(status))
          return 'finish needs status "done", "deferred" or "waiting".'
        const summary = text(args.summary)
        if (!summary) return 'finish needs a summary: what the model holds, and what it leaves open.'
        const score = Number(args.self_score)
        if (!Number.isInteger(score) || score < 0 || score > 100)
          return 'finish needs self_score, a whole number from 0 to 100.'
        const concerns = sentences(args.concerns)
        const doubts = deps.copiedConcerns
        // Only of a model handed in as complete: a later attempt on any other is asked again. And only while the
        // worker can still answer: a finish refused in the last round would be lost.
        const left =
          status === 'done' && !ctx.lastRound ? doubts?.unanswered(args.copied_concerns, concerns) : null
        if (left) return left
        const openPoints = Array.isArray(args.open_points) ? args.open_points.map(String).slice(0, 30) : []
        const asked = await deps.objections?.unanswered(args.kept_entries)
        if (asked) return asked
        await deps.objections?.settle(args.kept_entries)
        let out: { recorded: boolean; status: string; repeat?: boolean }
        try {
          out = await attempts.finish(deps.api, deps.attemptId, {
            status,
            summary,
            self_score: score,
            concerns,
            ...(doubts ? { copied_concerns: doubts.answers(args.copied_concerns) } : {}),
            open_points: openPoints,
            ...(deps.recheck || deps.answersEntries ? { knowledge: answers(args.knowledge) } : {})
          })
        } catch (e) {
          // A re-check's entry without its answer: the backend's sentence names it, and the attempt goes on.
          if (e instanceof CoreError && e.code === 'finish_knowledge_unanswered') return e.message
          throw e
        }
        shown.dropped(ctx.unreadRounds)
        shown.finished(ctx.round)
        const said = out.repeat ? `Already finished with status "${out.status}"; that stands.` : 'Recorded.'
        return { result: `${said} The run checks the model now; this attempt ends here.`, terminal: true }
      }
      default:
        return `action is one of ${ACTIONS.join(', ')}.`
    }
  }
  return {
    spec: {
      type: 'function',
      function: {
        name: 'orchestration',
        description: ORCHESTRATION_DESCRIPTION,
        parameters: {
          type: 'object',
          properties: {
            action: { type: 'string', enum: [...ACTIONS] },
            query: { type: 'string' },
            family: {
              type: 'string',
              description:
                'knowledge_search: another family to search. wrong_family: the family the product belongs to, or "none".'
            },
            id: { type: 'string', description: 'A knowledge entry, e.g. K-0003.' },
            version: { type: 'integer', minimum: 1 },
            how: { type: 'string' },
            topic: { type: 'string' },
            key: { type: 'string' },
            low: { type: 'number' },
            high: { type: 'number' },
            estimated: { type: 'boolean' },
            scope: {
              type: 'object',
              properties: {
                material: { type: 'string' },
                process: { type: 'string' },
                region: { type: 'string' },
                period: { type: 'string' }
              }
            },
            distinct_from: { type: 'array', items: { type: 'string' } },
            same_as: {
              type: 'string',
              description: 'need_decision: the open decision need it is the same choice as.'
            },
            reason: { type: 'string' },
            beyond_order: {
              type: 'string',
              description:
                'knowledge_replace, when it asks for it: what shows the entry wrong for products your work order does not cover.'
            },
            database: { type: 'string', description: 'precedents: the released model to read.' },
            adapts: {
              type: 'string',
              description:
                'The marker of the assumption to replace or drop, as the model shows it, e.g. A-1f3c9e.'
            },
            drop: { type: 'boolean' },
            target: {
              type: 'object',
              properties: {
                kind: { type: 'string', enum: ['exchange', 'process', 'parameter'] },
                database: { type: 'string' },
                code: { type: 'string' },
                exchange: { type: 'string', description: "The exchange's uid." },
                name: { type: 'string', description: "The parameter's name." }
              },
              required: ['kind', 'database']
            },
            statement: { type: 'string' },
            value: { type: 'number' },
            unit: { type: 'string' },
            basis: { type: 'string' },
            range_basis: {
              type: 'string',
              description: 'assume, with low and high: where the two bounds come from, in a few words.'
            },
            knowledge_id: { type: 'string' },
            question: { type: 'string' },
            affects: { type: 'string' },
            consequence: { type: 'string' },
            options: { type: 'array', items: { type: 'string' } },
            info_needed: { type: 'string' },
            field: { type: 'string', description: 'doubt_data: the delivered field, as <product> names it.' },
            likely: {
              type: 'string',
              description: 'doubt_data: the right value as you take it, with its unit.'
            },
            status: { type: 'string', enum: [...STATUSES] },
            summary: { type: 'string' },
            self_score: { type: 'integer', minimum: 0, maximum: 100 },
            concerns: { type: 'array', maxItems: MAX_CONCERNS, items: { type: 'string' } },
            copied_concerns: {
              type: 'array',
              description: 'finish, when the briefing has <copied_concerns>: one answer for each.',
              items: {
                type: 'object',
                properties: {
                  n: { type: 'integer', minimum: 1, description: "The concern's number there." },
                  result: { type: 'string', enum: [...CONCERN_RESULTS] },
                  reason: { type: 'string', description: 'With "settled": what is different in this model.' }
                },
                required: ['n', 'result']
              }
            },
            open_points: { type: 'array', items: { type: 'string' } },
            kept_entries: {
              type: 'array',
              description:
                'finish: the entries you wrote that a review objected to and you left, each with why.',
              items: {
                type: 'object',
                properties: { id: { type: 'string' }, reason: { type: 'string' } },
                required: ['id', 'reason']
              }
            },
            knowledge: {
              type: 'array',
              description: 'finish, when the briefing hands you entries to answer: one answer for each.',
              items: {
                type: 'object',
                properties: {
                  id: { type: 'string' },
                  version: { type: 'integer', minimum: 1 },
                  result: { type: 'string', enum: [...RECHECK_RESULTS] },
                  reason: { type: 'string' },
                  conflicts_with: {
                    type: 'array',
                    items: { type: 'string' },
                    description:
                      'Only with "unclear", and only when the entry contradicts them: ids of knowledge entries, ' +
                      '"profile: <setting>", "rule R3".'
                  }
                },
                required: ['id', 'version', 'result', 'reason']
              }
            }
          },
          required: ['action']
        }
      }
    },
    // Reads change nothing; assume writes a comment into the model (undoable on the bus); discard_copy empties the
    // worker's own copy, whose original stays a released model; the rest are the run's own records — a knowledge
    // entry is valid at once, but versioned, and corrected by the next. Nothing here is irreversible, so none of it
    // is refused in an unattended run.
    effectOf: (args) => (READS.has(String(args?.action)) ? 'read' : 'write'),
    run
  }
}
