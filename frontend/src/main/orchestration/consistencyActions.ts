/**
 * The `orchestration` tool's actions that keep a batch consistent (tool.ts dispatches them): write and
 * correct knowledge entries, record that this model uses one, claim a question the family will need, and
 * read the released models of the family. Each checks what it needs and answers in words the worker can
 * act on; a refusal of the knowledge base is passed on with the entries it names.
 *
 * The worker's read tools are fenced to its own model, so a precedent is read here: its brief (the same
 * deterministic description a comparison model gets, without results) and what the run recorded of it.
 *
 * A write's answer says what it did to whom. A bare `{"applied": …}` left a worker unsure whether apply had
 * changed its model, and a correction's list of other models, one of them "stale", read as work it had to do.
 */
import { knowledge, precedents, type KnowledgeEntry } from './consistencyRecords'
import { modelBrief } from './coreCalls'
import type { Reading } from './knowledgeShown'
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

/** As many as the backend takes (knowledge.py, MAX_DISTINCT): a refusal over several answers asks for every id
 *  named so far, and a cut list would meet the first ones again. */
const MAX_DISTINCT = 200
const ids = (v: unknown): string[] =>
  Array.isArray(v)
    ? v.map(String).slice(0, MAX_DISTINCT)
    : typeof v === 'string' && v.trim()
      ? [v.trim()]
      : []

const version = (v: unknown): number | null =>
  Number.isInteger(Number(v)) && Number(v) > 0 ? Number(v) : null

/** What a correction did: the entry as it stands now, and the other models that used an earlier version —
 *  each with its state, and one sentence on what happens to them, which is nothing the worker has to do. */
function correctionAnswer(out: { entry: KnowledgeEntry; affected?: Array<Record<string, unknown>> }) {
  // The record moves to the new version, the model does not: said in so many words, or "your model uses v2"
  // reads as a model already brought in line, and a worker that corrected the entry first skips the edit.
  const own =
    `Your model is on record as using ${out.entry.id} v${out.entry.version}; nothing in the model itself ` +
    'changed: make what the correction changes there yourself, if you have not yet.'
  const others = (out.affected ?? []).map((m) => ({
    model: String(m.database ?? ''),
    state: String(m.state ?? '')
  }))
  if (!others.length) return { entry: out.entry, note: `${own} No other model used an earlier version.` }
  return {
    entry: out.entry,
    affected: others,
    note:
      `${own} affected lists the other models that used an earlier version; nothing for you to do about ` +
      'them. A "stale" one had been published or accepted: it goes back to a person for review, with your ' +
      'reason. The others are not published yet, and go the same way if they still use the earlier version ' +
      'when they are.'
  }
}

/** `reading`: what the model has read of the knowledge base at this call, and how much one answer can show it
 *  (knowledgeShown.ts); a write and a correction send it, and wait until the worker has read what they need. */
export async function consistencyAction(
  action: string,
  args: Record<string, unknown>,
  deps: ToolDeps,
  reading: Reading
) {
  if (!deps.knowledge && action !== 'precedents')
    return 'The processing profile does not allow the knowledge base as a source: settle it from the allowed sources and record an estimate with assume.'
  switch (action) {
    case 'knowledge_write': {
      if (!text(args.topic) || !text(args.statement))
        return 'knowledge_write needs topic (the question, in a few words) and statement (the answer).'
      const out = await knowledge.write(
        deps.api,
        deps.attemptId,
        entryOf(args),
        ids(args.distinct_from),
        reading
      )
      if (!('refused' in out)) deps.wroteEntry?.()
      return asJson(out)
    }
    case 'knowledge_replace': {
      const v = version(args.version)
      if (!text(args.id) || v === null)
        return 'knowledge_replace needs id and version: the entry and the version you read.'
      if (!text(args.reason)) return 'knowledge_replace needs a reason: why the entry as it stands is wrong.'
      const { id: _id, version: _v, reason: _r, beyond_order: _b, ...rest } = args
      const out = await knowledge.replace(
        deps.api,
        deps.attemptId,
        text(args.id),
        v,
        entryOf(rest),
        text(args.reason),
        reading,
        text(args.beyond_order).slice(0, 2000)
      )
      if ('refused' in out) return asJson(out)
      deps.wroteEntry?.()
      return asJson(correctionAnswer(out))
    }
    case 'apply': {
      const v = version(args.version)
      if (!text(args.id) || v === null)
        return 'apply needs id and version: the entry your model uses, as you read it.'
      const out = await knowledge.apply(
        deps.api,
        deps.attemptId,
        text(args.id),
        v,
        text(args.how) || 'applied'
      )
      if ('refused' in out) return asJson(out)
      const at = `${out.applied.id} v${out.applied.version}`
      return asJson({
        ...out,
        note:
          `Recorded: your model uses ${at}, and a later correction of it names your model for review. That ` +
          'is all apply does: it changes nothing in the model.'
      })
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
