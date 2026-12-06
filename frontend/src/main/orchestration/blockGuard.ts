/**
 * Assumption blocks survive a rewrite of the text they stand in. A worker that edits a comment or a
 * parameter's description with the chat's tools sends the whole new text, and a model that writes it anew
 * leaves out the blocks `assume` put there — the gate then finds them missing, and the attempt is spent on
 * putting them back. So a batch worker's transport (taskWork.ts) keeps them: the block of an assumption
 * that still stands goes back into the new text as it was, at the end, and a line the new text begins with
 * such a marker is that block again (an assumption changes with `assume`, not by editing its line).
 *
 * Everything else is written as sent: a marker typed by hand, and the line of an assumption that was
 * replaced or dropped — the gate asks for those to go, so an edit must be able to take them out. The writes
 * `assume` makes itself, which take out a replaced or dropped block, pass as they are (`writtenByAssume`).
 *
 * A write whose blocks cannot be checked is not sent: a text that cannot be read, or records that cannot be,
 * would let it erase them unseen. Only a target the backend does not know goes through, for its own answer.
 *
 * Only a batch worker's turn goes through here: in the chat and for MCP clients a comment is written as it
 * is sent, and a person at the window edits blocks like any other text.
 */
import { CoreError, parameters, process, type Transport } from './coreCalls'
import { writtenByAssume } from './assumptions'
import { isStanding, tasks } from './runRecords'

const BLOCK = /^\s*\[(A-[0-9a-f]{6})\]/

/** The marker a line begins with, as a block of `assume` does. */
const blockMarker = (line: string): string | null => BLOCK.exec(line)?.[1] ?? null

/** Whether `text` has a line beginning with a marker: only then can a write lose a block. */
const hasBlock = (text: string): boolean => text.split('\n').some((l) => blockMarker(l) !== null)

/**
 * `after` with the blocks of `before` whose marker is in `standing`: a line of `after` that begins with such
 * a marker becomes that block (once), and a block `after` does not carry is added at the end, on a line of
 * its own, in the order `before` had them. Every other line of `after` stays as it is.
 */
export function keepBlocks(before: string, after: string, standing: ReadonlySet<string>): string {
  const blocks = new Map<string, string>()
  for (const line of before.split('\n')) {
    const m = blockMarker(line)
    if (m && standing.has(m) && !blocks.has(m)) blocks.set(m, line.trim())
  }
  if (!blocks.size) return after
  const placed = new Set<string>()
  const lines: string[] = []
  for (const line of after.split('\n')) {
    const m = blockMarker(line)
    if (!m || !blocks.has(m)) lines.push(line)
    else if (!placed.has(m)) {
      placed.add(m)
      lines.push(blocks.get(m)!)
    }
  }
  const missing = [...blocks].filter(([m]) => !placed.has(m)).map(([, block]) => block)
  if (!missing.length) return lines.join('\n')
  const kept = lines.join('\n').replace(/\s+$/, '')
  return kept ? [kept, ...missing].join('\n') : missing.join('\n')
}

/** One text a write replaces: what it is now, and how to put the kept version into the body. */
interface Rewrite {
  now: () => Promise<string | null>
  next: string
  put: (body: Record<string, unknown>, text: string) => void
}

type Body = Record<string, unknown>
const str = (v: unknown): string | null => (typeof v === 'string' ? v : null)

/** The texts a request replaces, read through `read`; empty for every request that replaces none. */
function rewrites(method: string, path: string, body: Body, read: Transport): Rewrite[] {
  if (method !== 'POST') return []
  const comment = str(body.comment)
  const processText = async (db: unknown, code: unknown, uid?: unknown): Promise<string | null> => {
    const detail = await process(read, String(db ?? ''), String(code ?? ''))
    if (uid === undefined) return detail.activity.comment ?? ''
    return detail.exchanges.find((e) => e.uid === uid)?.comment ?? null
  }
  const params = async (db: unknown): Promise<Map<string, string>> =>
    new Map((await parameters(read, String(db ?? ''))).map((p) => [p.name, p.description ?? '']))
  if (path === '/api/v1/model/activities/fields' && comment !== null)
    return [
      {
        now: () => processText(body.database, body.code),
        next: comment,
        put: (b, t) => void (b.comment = t)
      }
    ]
  if (path === '/api/v1/model/exchanges/comment' && comment !== null)
    return [
      {
        now: () => processText(body.activity_database, body.activity_code, body.uid),
        next: comment,
        put: (b, t) => void (b.comment = t)
      }
    ]
  const description = str(body.description)
  if (path === '/api/v1/params' && description !== null)
    return [
      {
        now: async () => (await params(body.database)).get(String(body.name ?? '').trim()) ?? null,
        next: description,
        put: (b, t) => void (b.description = t)
      }
    ]
  if (path === '/api/v1/params/bulk' && Array.isArray(body.parameters)) {
    let all: Promise<Map<string, string>> | null = null
    return body.parameters.flatMap((item: unknown, i: number) => {
      const it = (item && typeof item === 'object' ? item : {}) as Body
      const text = str(it.description)
      if (text === null || it.action === 'delete') return []
      return [
        {
          now: async () => (await (all ??= params(body.database))).get(String(it.name ?? '').trim()) ?? null,
          next: text,
          put: (b: Body, t: string) =>
            void ((b.parameters as Body[])[i] = { ...(b.parameters as Body[])[i], description: t })
        }
      ]
    })
  }
  return []
}

/** The answer to a write whose blocks could not be checked: nothing was written, and the same call may be sent
 *  again. */
export const UNCHECKED = {
  status: 503,
  body: {
    error: {
      message:
        'Not written: the assumption blocks in this text could not be checked just now, and the write could ' +
        'have removed them. Send the same call again.',
      code: 'assumption_blocks_unchecked'
    }
  }
}

/**
 * `api` for a batch worker's turn on task `taskId`: a write that replaces a comment or a parameter's
 * description keeps the blocks of the assumptions that stand (`keepBlocks`). Reads go through as they are;
 * a write whose blocks cannot be checked is answered with `UNCHECKED`.
 */
export function keepingBlocks(api: Transport, taskId: string): Transport {
  return async (method, path, body, headers) => {
    if (!body || typeof body !== 'object' || writtenByAssume(body)) return api(method, path, body, headers)
    const read: Transport = (m, p, b, h) => api(m, p, b, { ...headers, ...h })
    const edits = rewrites(method, path, body as Body, read)
    if (!edits.length) return api(method, path, body, headers)
    let before: Array<string | null>
    try {
      before = await Promise.all(edits.map((e) => e.now()))
    } catch (e) {
      // No such process or parameter: the write fails as well, and the backend says why in its own words.
      if (e instanceof CoreError && e.status >= 400 && e.status < 500) return api(method, path, body, headers)
      return UNCHECKED
    }
    if (!before.some((t) => t !== null && hasBlock(t))) return api(method, path, body, headers)
    let standing: Set<string>
    try {
      standing = new Set(
        (await tasks.assumptions(api, taskId)).filter(isStanding).map((a) => a.marker ?? a.id)
      )
    } catch {
      return UNCHECKED
    }
    const copy: Body = structuredClone(body as Body)
    edits.forEach((e, i) => e.put(copy, keepBlocks(before[i] ?? '', e.next, standing)))
    return api(method, path, copy, headers)
  }
}
