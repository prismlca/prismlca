/**
 * The worker's doors into the PrismLCA core: every backend route outside /api/v1/orchestration that a
 * batch run calls itself, in one file. The fence (orchestrationFence.test.ts) lists each route with its
 * method and the reason, so a new door is a visible line in the same diff that needs it.
 *
 * A batch run builds models, so unlike the rest of the mode it writes to the core: it creates a model,
 * files it in the portfolio's folder of the model list, prefills its study, opens its chat and writes an
 * assumption's block into a comment. It does so only
 * while it holds the workspace reservation, with the run's token on every request (workerHost.ts), and
 * only while the mode is switched on — switching it off stops the run before anything else is written.
 * What the agent itself writes goes through the chat's own tools, not through here.
 */
import type { TreeFolder } from '../../shared/folderTree'
import type { AiIpcDeps } from '../ipc/shared'

export type Transport = AiIpcDeps['apiRequest']

const enc = encodeURIComponent

/** A refusal from the core, with the backend's own sentence and code. */
export class CoreError extends Error {
  constructor(
    message: string,
    readonly status: number,
    readonly code?: string
  ) {
    super(message)
  }
}

export async function call<T>(
  api: Transport,
  method: string,
  path: string,
  body?: unknown,
  headers?: Record<string, string>
): Promise<T> {
  const { status, body: out } = await api(method, path, body, headers)
  if (status === 0 || status >= 400) {
    const err = (out as { error?: { message?: string; code?: string } } | null)?.error
    throw new CoreError(err?.message ?? `HTTP ${status} from ${method} ${path}`, status, err?.code)
  }
  return out as T
}

// -- the workspace reservation ------------------------------------------------------------------------

export const acquireWorkspace = (api: Transport, label: string): Promise<{ token: string }> =>
  call(api, 'POST', '/api/v1/reservation/acquire', { label })

export const releaseWorkspace = (api: Transport, token: string): Promise<{ released: boolean }> =>
  call(api, 'POST', '/api/v1/reservation/release', { token })

/** Give one model of the held workspace to the person: their writes to it pass from now on, and its chat
 *  is no longer the run's (engine/reservation.py `hand_over`). */
export const handOver = (
  api: Transport,
  token: string,
  database: string,
  chatId: string | null
): Promise<{ ok: boolean }> =>
  call(api, 'POST', '/api/v1/reservation/hand-over', { token, database, chat_id: chatId })

export const ownChat = (api: Transport, token: string, chatId: string): Promise<{ ok: boolean }> =>
  call(api, 'POST', '/api/v1/reservation/chats', { token, chat_id: chatId })

// -- provisioning a model -------------------------------------------------------------------------------

/** The model created with this birth id, if it still exists (under whatever name it has now). */
export const modelBorn = async (api: Transport, birth: string): Promise<string | null> =>
  (await bornState(api, birth)).database

/** The same, and whether it is a copy whose copying was cut off (half made). */
export const bornState = (
  api: Transport,
  birth: string
): Promise<{ database: string | null; pending: boolean }> =>
  call(api, 'GET', `/api/v1/databases/born/${enc(birth)}`)

/** Copy a released model as a follower's start, carrying the follower's birth id. */
export const copyModel = (
  api: Transport,
  source: string,
  name: string,
  birth: string,
  turn: string
): Promise<unknown> =>
  call(
    api,
    'POST',
    '/api/v1/databases/foreground/duplicate',
    { source, name, birth },
    { 'X-Prism-Turn': turn }
  )

/** Empty a model in place: its processes, parameters and content go, its name and birth stay (discardCopy.ts).
 *  `expectModel`: its model hash (`modelState`); emptied only while it still has it, or already empty. */
export const emptyModel = (
  api: Transport,
  database: string,
  expectModel: string,
  turn: string
): Promise<{ changed: boolean }> =>
  call(
    api,
    'POST',
    '/api/v1/model/empty',
    { database, source: 'ai', expect_model: expectModel },
    { 'X-Prism-Turn': turn }
  )

/** Delete a copy the run made and could not finish (found half made by its birth id). */
export const deleteModel = (api: Transport, database: string, turn: string): Promise<unknown> =>
  call(
    api,
    'POST',
    '/api/v1/databases/foreground/delete',
    { database, source: 'ai' },
    { 'X-Prism-Turn': turn }
  )

/** Which code of a copied model is which code of its original (engine/copy_map.py). */
export const copyMap = (
  api: Transport,
  database: string
): Promise<{ processes: Record<string, string>; exchanges: Record<string, string> }> =>
  call(api, 'GET', `/api/v1/databases/copy-map?database=${enc(database)}`)

/** What a worker is told about another model of its family it learns from (deterministic Markdown). */
export const modelBrief = async (api: Transport, database: string): Promise<string> =>
  (await call<{ markdown: string }>(api, 'GET', `/api/v1/study/comparison-brief?database=${enc(database)}`))
    .markdown

/** Every database of the workspace with its kind: "foreground", "background" or "biosphere". */
export const databases = (api: Transport): Promise<Array<{ name: string; kind: string }>> =>
  call(api, 'GET', '/api/v1/databases')

/** The model names a new model named like `base` could clash with (names compare loosely): the few that
 *  matter, not every model of a workspace of thousands. */
export const namesLike = (api: Transport, base: string): Promise<string[]> =>
  call<{ names: string[] }>(
    api,
    'GET',
    `/api/v1/orchestration/model-names?base=${encodeURIComponent(base.slice(0, 200) || 'Product')}`
  ).then((r) => r.names)

/** Create the model, carrying its birth id; `turn` files the audit line under the provisioning step. */
export const createModel = (api: Transport, name: string, birth: string, turn: string): Promise<unknown> =>
  call(api, 'POST', '/api/v1/databases/foreground', { name, birth }, { 'X-Prism-Turn': turn })

// -- the portfolio's folder in the model list ---------------------------------------------------------

export interface ModelFolders {
  /** `parent`: the folder around it, absent at the top. */
  folders: TreeFolder[]
  /** Which model sits in which folder; a model in none is not in the map. */
  of: Record<string, string>
}

export const modelFolders = (api: Transport): Promise<ModelFolders> =>
  call(api, 'GET', '/api/v1/databases/folders')

export const createFolder = (api: Transport, name: string): Promise<TreeFolder> =>
  call(api, 'POST', '/api/v1/databases/folders', { name })

export const fileModel = (api: Transport, database: string, folderId: string): Promise<unknown> =>
  call(api, 'POST', '/api/v1/databases/folders/assign', { database, folder_id: folderId })

export const setStudy = (
  api: Transport,
  database: string,
  fields: Record<string, string>,
  turn: string
): Promise<unknown> =>
  call(api, 'POST', '/api/v1/study', { database, ...fields, source: 'ai' }, { 'X-Prism-Turn': turn })

export const createChat = (api: Transport, database: string, title: string): Promise<{ id: string }> =>
  call(api, 'POST', `/api/v1/ai/chats/${enc(database)}`, { title })

/** A chat's stored messages, the history the next turn carries; null when the chat is gone. */
export async function chatMessages(
  api: Transport,
  database: string,
  chatId: string
): Promise<Array<{ role: 'user' | 'assistant'; content: string }> | null> {
  try {
    const chat = await call<{ messages?: Array<{ role: string; content?: string }> }>(
      api,
      'GET',
      `/api/v1/ai/chats/${enc(database)}/${enc(chatId)}`
    )
    return (chat.messages ?? [])
      .filter((m) => m.role === 'user' || m.role === 'assistant')
      .map((m) => ({ role: m.role as 'user' | 'assistant', content: m.content ?? '' }))
  } catch (e) {
    if (e instanceof CoreError && e.status === 404) return null
    throw e
  }
}

// -- what the gates and the briefing read -------------------------------------------------------------

export interface ReferenceCandidate {
  code: string
  name?: string
  unit?: string
  is_root: boolean
}

export const referenceCandidates = async (api: Transport, db: string): Promise<ReferenceCandidate[]> =>
  (await call<{ candidates: ReferenceCandidate[] }>(api, 'GET', `/api/v1/model/reference/${enc(db)}`))
    .candidates

export const health = (
  api: Transport,
  db: string
): Promise<{
  summary: { error: number; warning: number }
  findings?: Array<{ severity: string; message?: string }>
}> => call(api, 'GET', `/api/v1/model/health/${enc(db)}`)

export interface MethodScore {
  method: string[]
  score: number | null
  unit?: string
}

export const computeMethods = (
  api: Transport,
  db: string,
  code: string,
  methods: string[][]
): Promise<{ results: MethodScore[]; not_computed?: Array<{ method: unknown; reason?: string }> }> =>
  call(api, 'POST', '/api/v1/calc/lcia', { database: db, code, methods, partial: true })

/** One contribution analysis of the lead method, for the share each standing assumption's input has. */
export const contribution = <T>(
  api: Transport,
  db: string,
  code: string,
  method: string[],
  cutoff: number
): Promise<T> => call(api, 'POST', '/api/v1/calc/contribution', { database: db, code, method, cutoff })

/** The model's review log, oldest first (ai/tools/groups/reviewHistory.ts reads it). */
export const reviewLog = (api: Transport, db: string): Promise<unknown> =>
  call(api, 'GET', `/api/v1/provenance/review?database=${enc(db)}`)

/** A one-at-a-time sensitivity run over the named parameters of the model, for the share of the lead result
 *  each standing parameter assumption carries. */
export const tornado = <T>(
  api: Transport,
  db: string,
  code: string,
  method: string[],
  params: string[],
  delta: number
): Promise<T> =>
  call(api, 'POST', '/api/v1/calc/sensitivity/tornado', {
    database: db,
    code,
    methods: [method],
    delta,
    params
  })

export const study = (api: Transport, db: string): Promise<Record<string, unknown>> =>
  call(api, 'GET', `/api/v1/study?database=${enc(db)}`)

export interface ReviewEvidence {
  review_id: string
  model_fingerprint: string | null
  fp_schema: number | null
  complete: boolean
  gaps: string[]
  partial: boolean
  tagged: boolean
  no_findings: boolean
  /** `grade`: the group the reviewer put the finding under (blocking, should_fix, worth_a_look). */
  findings: Array<{
    id: string
    finding: string
    grade?: string | null
    resolution: string | null
    reason: string | null
  }>
  unresolved: string[]
}

export const reviewEvidence = (api: Transport, db: string): Promise<ReviewEvidence | null> =>
  call(api, 'GET', `/api/v1/provenance/review/${enc(db)}/evidence`)

/** The model's own hash and the fingerprint schema it was taken under: the pair review_model records,
 *  so it is compared with this and never with the combined fingerprint, which mixes in methods. */
export const modelState = async (api: Transport, db: string): Promise<{ model: string; schema: number }> => {
  const r = await call<{ model: string; schema: number }>(api, 'POST', '/api/v1/model/fingerprint', {
    database: db
  })
  return { model: r.model, schema: r.schema }
}

export const auditOfTurn = (
  api: Transport,
  turn: string
): Promise<Array<{ action?: string; summary?: string; database?: string }>> =>
  call(api, 'GET', `/api/v1/model/audit?turn=${enc(turn)}`)

export interface Tag {
  dimension: string
  value: string
}

export interface GraphNode {
  id?: string
  database?: string
  code?: string
  name?: string
  unit?: string
  tags?: Tag[]
}

/** The model's processes, their links, and the outside inputs (background, library) they draw on. */
export const graph = (
  api: Transport,
  db: string
): Promise<{
  nodes: GraphNode[]
  edges: Array<{ tags?: Tag[] }>
  bg_edges?: Array<{ tags?: Tag[] }>
  bg_nodes?: GraphNode[]
}> => call(api, 'GET', `/api/v1/model/graph/${enc(db)}`)

export interface Parameter {
  name: string
  amount?: number | null
  formula?: string | null
  unit?: string | null
  description?: string | null
}

export const parameters = (api: Transport, db: string): Promise<Parameter[]> =>
  call(api, 'GET', `/api/v1/params?database=${enc(db)}`)

export const process = (
  api: Transport,
  db: string,
  code: string
): Promise<{
  activity: { comment?: string; name?: string }
  exchanges: Array<{ uid: string | null; comment?: string | null }>
}> => call(api, 'GET', `/api/v1/model/activity?database=${enc(db)}&code=${enc(code)}`)

// -- an assumption's block in the model (orchestration `assume`) --------------------------------------

export const setExchangeComment = (
  api: Transport,
  db: string,
  code: string,
  uid: string,
  comment: string
): Promise<unknown> =>
  call(api, 'POST', '/api/v1/model/exchanges/comment', {
    activity_database: db,
    activity_code: code,
    uid,
    comment,
    source: 'ai'
  })

export const setProcessComment = (
  api: Transport,
  db: string,
  code: string,
  comment: string
): Promise<unknown> =>
  call(api, 'POST', '/api/v1/model/activities/fields', { database: db, code, comment, source: 'ai' })

/** Only the description: the parameter's value, formula and rule stay as they are (engine/params.py). */
export const setParameterDescription = (
  api: Transport,
  db: string,
  name: string,
  description: string
): Promise<unknown> => call(api, 'POST', '/api/v1/params', { database: db, name, description, source: 'ai' })

// -- carrying a work order out ------------------------------------------------------------------------------

/** One step of a work order's plan, as the dry run materialized it: what it acts on and the value it sets. */
export interface PlanStep {
  kind: string
  after: unknown
  process?: string
  uid?: string
  name?: string
  field?: string
}

/** Make one step true through the core. Every step sets an absolute value, so it is safe to send again;
 *  `turn` (the operation's id) files the audit line under the step. */
export function writeStep(api: Transport, db: string, step: PlanStep, turn: string): Promise<unknown> {
  const after = (step.after ?? {}) as Record<string, unknown>
  const at = { activity_database: db, activity_code: step.process, uid: step.uid, source: 'ai' }
  const h = { 'X-Prism-Turn': turn }
  switch (step.kind) {
    case 'replace_supplier': {
      const [input_database, input_code] = (after.input as [string, string] | undefined) ?? ['', '']
      return call(api, 'POST', '/api/v1/model/exchanges/input', { ...at, input_database, input_code }, h)
    }
    case 'set_amount':
      return call(api, 'POST', '/api/v1/model/exchanges/amount', { ...at, amount: after.amount }, h)
    case 'set_formula':
      return call(api, 'POST', '/api/v1/params/exchange-formula', { ...at, formula: after.formula }, h)
    case 'set_parameter': {
      // A plain value is sent with an empty formula: without it the parameter keeps its formula, which
      // overrides the value again on the next recalculation.
      const value = after.formula ? after : { ...after, formula: '' }
      return call(api, 'POST', '/api/v1/params', { database: db, name: step.name, ...value, source: 'ai' }, h)
    }
    case 'add_tag':
      return call(
        api,
        'POST',
        '/api/v1/model/tags',
        { database: db, code: step.process, ...after, source: 'ai' },
        h
      )
    case 'set_study_field':
      return setStudy(api, db, { [step.field ?? '']: String(after.value ?? '') }, turn)
    default:
      return Promise.reject(new Error(`A plan step of kind “${step.kind}” cannot be carried out.`))
  }
}

/** Put a model back as a backup holds it, in place (engine/model_restore.py). A person's action: their
 *  name stands on it in the audit log, filed under the restore operation's id. */
export const restoreModel = (
  api: Transport,
  plan: { model: string; point: Record<string, unknown>; expect_content: string | null; force: boolean },
  turn: string
): Promise<{ model: string; content: string; changed: boolean }> =>
  call(
    api,
    'POST',
    '/api/v1/model/restore',
    {
      database: plan.model,
      point: plan.point,
      expect_content: plan.expect_content,
      force: plan.force,
      source: 'user'
    },
    { 'X-Prism-Turn': turn }
  )
