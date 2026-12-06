/**
 * A scripted backend for the batch run's tests: each route answers from a handler, every request is
 * recorded with its headers. A handler that throws a `Refusal` answers with that status and message.
 */
import type { Transport } from '../coreCalls'

export interface Seen {
  method: string
  path: string
  body: unknown
  headers?: Record<string, string>
}

export class Refusal {
  constructor(
    readonly status: number,
    readonly message: string,
    readonly code?: string
  ) {}
}

type Handler = (body: any, path: string) => unknown

/** Routes are "METHOD /path-prefix"; the longest matching prefix answers. */
export function fakeBackend(routes: Record<string, Handler>): { api: Transport; seen: Seen[] } {
  const seen: Seen[] = []
  const keys = Object.keys(routes).sort((a, b) => b.length - a.length)
  const api: Transport = async (method, path, body, headers) => {
    seen.push({ method, path, body, headers })
    const key = keys.find((k) => {
      const [m, prefix] = k.split(' ')
      return m === method && path.startsWith(prefix)
    })
    if (!key) return { status: 404, body: { error: { message: `no route ${method} ${path}` } } }
    try {
      return { status: 200, body: await routes[key](body, path) }
    } catch (e) {
      if (e instanceof Refusal)
        return { status: e.status, body: { error: { message: e.message, code: e.code } } }
      throw e
    }
  }
  return { api, seen }
}
