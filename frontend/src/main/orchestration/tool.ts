/**
 * The `orchestration` tool: what a batch worker has besides the chat's tools — the knowledge base to
 * search, the fixed rules to read again, its assumptions and decision needs to record, and `finish`, the
 * call that ends its attempt. Offered only to an unattended turn of a batch run, through the tool slot
 * (batchPolicy.ts): no catalogue entry, nothing for an MCP client, nothing in the chat.
 *
 * One tool, one action per call; each action checks what it needs and answers with what to do instead
 * of loosening the schema. Bound to one attempt: every record it writes names that attempt, so a late
 * call of a stopped attempt cannot land on the next one (the backend refuses writes to an ended attempt).
 */
import type { Tool, ToolCtx } from '../ai/tools'
import type { Transport } from './coreCalls'
import { renderAssumption } from './assumptions'
import { attempts, tasks, type Briefing } from './runRecords'

export interface ToolDeps {
  /** The run's own records, with the reservation token (workerHost.ts). */
  api: Transport
  taskId: string
  attemptId: string
  rules: Briefing['rules']
  family: string | null
  /** Whether the profile allows the knowledge base as a source (allowed_sources). */
  knowledge: boolean
}

const ACTIONS = ['knowledge_search', 'rules', 'assume', 'need_decision', 'finish'] as const
type Action = (typeof ACTIONS)[number]
const STATUSES = ['done', 'deferred', 'waiting'] as const

export const ORCHESTRATION_DESCRIPTION = `orchestration — the batch's shared memory and your way to finish. Only in orchestrated runs.

Before you settle a value or a method choice that the product data, the profile and the fixed rules
do not settle, search the knowledge base: other runs of this batch may have decided it already.

Actions:
- knowledge_search {query, family?}: entries that apply, most specific first. Read the scope: an entry
  for "shampoo" does not apply to conditioner unless it says so.
- rules: the fixed rules again, with their ids.
- assume {target, statement, value?, unit?, basis, knowledge_id?}: an assumption for THIS product. It is
  written into the model as a marked block in the comment of the exchange or process, or in the
  description of the parameter — you do not write it there yourself. target is
  {kind: "exchange", database, code, exchange: <the exchange's uid>}, {kind: "process", database, code}
  or {kind: "parameter", database, name}. Record it after the exchange, process or parameter exists.
- need_decision {question, affects, consequence, options?, info_needed}: a choice no basis settles (the
  data contradicts itself, or it fits products that would be modelled very differently), AND that moves
  the result noticeably. Not for what the profile already decides, and not for a value you can estimate
  from a typical value, a similar product or a calculation: record that with \`assume\` and go on, even
  when it matters. A decision need is answered only after this run: go on with everything that does not
  depend on it, then finish with status "waiting".
- finish {status, summary, self_score, self_reason, open_points?}: exactly once, at the end; the run ends
  with this call. status: "done" (model complete), "deferred" (it cannot be modelled responsibly yet — say
  why), or "waiting" (a decision need is open). self_score: 0–100, how far you would trust this model
  in a customer report, with one sentence why.`

const text = (v: unknown): string => (typeof v === 'string' ? v.trim() : '')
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

export function orchestrationTool(deps: ToolDeps): Tool {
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
        const entries = await tasks.knowledge(deps.api, deps.taskId, query, text(args.family) || undefined)
        return asJson(
          entries.length
            ? { entries }
            : {
                entries: [],
                note: 'No entry applies. Settle it from the data, the profile and the rules; record an estimate with assume.'
              }
        )
      }
      case 'rules':
        return rulesText(deps.rules)
      case 'assume':
        return asJson(await renderAssumption(args, deps, ctx))
      case 'need_decision': {
        const question = text(args.question)
        if (!question) return 'need_decision needs the question, as one sentence a person can answer.'
        const options = Array.isArray(args.options) ? args.options.map(String).slice(0, 10) : []
        const need = await attempts.needDecision(deps.api, deps.attemptId, {
          question,
          affects: text(args.affects),
          consequence: text(args.consequence),
          options,
          info_needed: text(args.info_needed)
        })
        return (
          `Recorded as ${need.id}. Go on with everything that does not depend on it, then finish with ` +
          'status "waiting".'
        )
      }
      case 'finish': {
        const status = text(args.status)
        if (!(STATUSES as readonly string[]).includes(status))
          return 'finish needs status "done", "deferred" or "waiting".'
        const summary = text(args.summary)
        if (!summary) return 'finish needs a summary: what the model holds, and what it leaves open.'
        const score = Number(args.self_score)
        if (!Number.isInteger(score) || score < 0 || score > 100)
          return 'finish needs self_score, a whole number from 0 to 100, and self_reason in one sentence.'
        const openPoints = Array.isArray(args.open_points) ? args.open_points.map(String).slice(0, 30) : []
        const out = await attempts.finish(deps.api, deps.attemptId, {
          status,
          summary,
          self_score: score,
          self_reason: text(args.self_reason),
          open_points: openPoints
        })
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
            family: { type: 'string' },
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
            knowledge_id: { type: 'string' },
            question: { type: 'string' },
            affects: { type: 'string' },
            consequence: { type: 'string' },
            options: { type: 'array', items: { type: 'string' } },
            info_needed: { type: 'string' },
            status: { type: 'string', enum: [...STATUSES] },
            summary: { type: 'string' },
            self_score: { type: 'integer', minimum: 0, maximum: 100 },
            self_reason: { type: 'string' },
            open_points: { type: 'array', items: { type: 'string' } }
          },
          required: ['action']
        }
      }
    },
    // Reads change nothing; assume writes a comment into the model (undoable on the bus); the rest are the
    // run's own records. Nothing here is irreversible, so none of it is refused in an unattended run.
    effectOf: (args) => (args?.action === 'knowledge_search' || args?.action === 'rules' ? 'read' : 'write'),
    run
  }
}
