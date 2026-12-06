/**
 * The `orchestration` tool's actions that keep a batch consistent (tool.ts dispatches them): write and
 * correct knowledge entries, record that this model uses one, claim a question the family will need, and
 * read the released models of the family. Each checks what it needs and answers in words the worker can
 * act on; a refusal of the knowledge base is passed on with the entries it names.
 *
 * The worker's read tools are fenced to its own model, so a precedent is read here: its brief (the same
 * deterministic description a comparison model gets, without results) and what the run recorded of it.
 */
import { knowledge, precedents } from './consistencyRecords'
import { modelBrief } from './coreCalls'
import type { ToolDeps } from './tool'

const text = (v: unknown): string => (typeof v === 'string' ? v.trim() : '')
const asJson = (v: unknown): string => JSON.stringify(v)
const ENTRY_FIELDS = [
  'topic',
  'statement',
  'basis',
  'key',
  'value',
  'unit',
  'low',
  'high',
  'estimated',
  'scope'
]

/** The entry's fields as the worker gave them; only those it named (a replacement keeps the rest). */
function entryOf(args: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(ENTRY_FIELDS.filter((k) => args[k] !== undefined).map((k) => [k, args[k]]))
}

const ids = (v: unknown): string[] =>
  Array.isArray(v) ? v.map(String).slice(0, 20) : typeof v === 'string' && v.trim() ? [v.trim()] : []

const version = (v: unknown): number | null =>
  Number.isInteger(Number(v)) && Number(v) > 0 ? Number(v) : null

export async function consistencyAction(action: string, args: Record<string, unknown>, deps: ToolDeps) {
  if (!deps.knowledge && action !== 'precedents')
    return 'The processing profile does not allow the knowledge base as a source: settle it from the allowed sources and record an estimate with assume.'
  switch (action) {
    case 'knowledge_write': {
      if (!text(args.topic) || !text(args.statement))
        return 'knowledge_write needs topic (the question, in a few words) and statement (the answer).'
      return asJson(await knowledge.write(deps.api, deps.attemptId, entryOf(args), ids(args.distinct_from)))
    }
    case 'knowledge_replace': {
      const v = version(args.version)
      if (!text(args.id) || v === null)
        return 'knowledge_replace needs id and version: the entry and the version you read.'
      if (!text(args.reason)) return 'knowledge_replace needs a reason: why the entry as it stands is wrong.'
      const { id: _id, version: _v, reason: _r, ...rest } = args
      return asJson(
        await knowledge.replace(deps.api, deps.attemptId, text(args.id), v, entryOf(rest), text(args.reason))
      )
    }
    case 'apply': {
      const v = version(args.version)
      if (!text(args.id) || v === null)
        return 'apply needs id and version: the entry your model uses, as you read it.'
      return asJson(
        await knowledge.apply(deps.api, deps.attemptId, text(args.id), v, text(args.how) || 'applied')
      )
    }
    case 'claim': {
      if (!text(args.topic))
        return 'claim needs topic: the question you are about to research, as an entry would name it.'
      const scope =
        args.scope && typeof args.scope === 'object' ? (args.scope as Record<string, unknown>) : undefined
      return asJson(await knowledge.claim(deps.api, deps.attemptId, text(args.topic), scope))
    }
    case 'precedents': {
      if (!deps.sharePrecedents)
        return "The processing profile shows no product's model to another: build this one from its own data."
      const found = await precedents.list(deps.api, deps.taskId, text(args.query) || undefined)
      const database = text(args.database)
      if (!database)
        return asJson(
          found.length
            ? { precedents: found, note: 'Name one in database to read how it is built.' }
            : {
                precedents: [],
                note: 'Your family has no released model yet: build from the data and the rules.'
              }
        )
      const one = found.find((p) => p.database === database)
      if (!one)
        return `“${database}” is not a released model of your family: choose one of ${found.map((p) => `“${p.database}”`).join(', ') || '(none)'}.`
      return asJson({ ...one, model: await modelBrief(deps.api, database) })
    }
    default:
      return null
  }
}
