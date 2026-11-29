/**
 * OpenRouter's generation records, read for the research eval: what one request's server tools ran and what they
 * cost. The usage report counts the searches the model asked for, the ones refused at the cap included, and no
 * page fetches at all. The record (`GET /api/v1/generation?id=`, free of charge) names the engine, the pages
 * fetched and the tools' fee, and on an engine whose prices we know the fee gives the searches exactly.
 *
 * Read after a run, never during it: a lookup must not eat into a leg's clock, and a record shows up a few seconds
 * after its stream ends. The eval only — the app has no use for the record and opens no channel for it.
 */
import type { Billed, WebRequest } from './score'

export const GENERATION_URL = 'https://openrouter.ai/api/v1/generation'

/**
 * The server tools' price per call by search engine. OpenRouter's own engine (Exa) bills a flat fee per search and
 * per page fetched, and the fee in every record we have read came out at exactly these. Another engine — a model
 * vendor's own search — bills otherwise; its searches stay unknown rather than guessed.
 */
const PRICES: Record<string, { search: number; page: number }> = { exa: { search: 0.007, page: 0.001 } }

const num = (v: unknown): number | null => (typeof v === 'number' && Number.isFinite(v) ? v : null)

/** The figures of one record's `data` that the eval reads. */
export function billedFrom(d: Record<string, unknown>): Billed {
  const engine = typeof d.web_search_engine === 'string' && d.web_search_engine ? d.web_search_engine : null
  // `null` there means none fetched; a record without the field says nothing about pages.
  const pages = 'num_fetches' in d ? (num(d.num_fetches) ?? 0) : null
  // The record of a request whose server tools ran books their fee alone, the model's tokens elsewhere. One that
  // books tokens gives the fee apart only where no tool ran, nothing searched and nothing fetched: then it is none.
  const tokens = (num(d.tokens_prompt) ?? 0) + (num(d.tokens_completion) ?? 0)
  const total = num(d.total_cost)
  const idle = !(num(d.num_search_results) ?? 0) && pages === 0
  const feeUsd = total === null ? null : tokens === 0 ? total : idle ? 0 : null
  const price = engine ? PRICES[engine] : undefined
  const n = price && feeUsd !== null && pages !== null ? (feeUsd - pages * price.page) / price.search : NaN
  // A fee that is not a whole number of searches at these prices means the prices have changed: no count then.
  const whole = Number.isFinite(n) && n > -0.01 && Math.abs(n - Math.round(n)) < 0.01
  const searches = idle && feeUsd === 0 ? 0 : whole ? Math.max(0, Math.round(n)) : null
  return { engine, searches, pages, feeUsd }
}

export interface ReadOptions {
  fetchImpl?: typeof fetch
  wait?: (ms: number) => Promise<void>
  /** Tries per record (default 5). */
  attempts?: number
  /** Pause between tries (default 2 s). */
  delayMs?: number
  /** The time all records of a run may take together (default 60 s); the rest stay unread. */
  budgetMs?: number
}

/** A record not there yet (404), the rate limit or a server fault: worth asking again after a pause. */
const passing = (status: number): boolean => status === 404 || status === 429 || status >= 500
/** The key or the account turned away: every later record would meet the same answer. */
const refused = (status: number): boolean => status === 401 || status === 403

/**
 * Read the generation record of every request that names one and has none yet, one request after another, and set
 * `billed` on it, or `unread` with the reason. A record that is not there yet or a passing failure is asked again
 * after a pause, within the time all of them may take. Never throws: the records are a measurement beside the run,
 * not part of it.
 */
export async function readRecords(
  requests: WebRequest[],
  key: string,
  opts: ReadOptions = {}
): Promise<void> {
  const fetchImpl = opts.fetchImpl ?? fetch
  const wait = opts.wait ?? ((ms: number) => new Promise<void>((ok) => setTimeout(ok, ms)))
  const attempts = opts.attempts ?? 5
  const delayMs = opts.delayMs ?? 2000
  const until = Date.now() + (opts.budgetMs ?? 60_000)
  let turnedAway = ''
  for (const w of requests) {
    if (!w.gen || w.billed) continue
    let reason = turnedAway || 'out of time'
    for (let i = 0; i < attempts && !turnedAway && Date.now() < until; i++) {
      if (i) await wait(delayMs)
      try {
        const res = await fetchImpl(`${GENERATION_URL}?id=${encodeURIComponent(w.gen)}`, {
          headers: { Authorization: `Bearer ${key}` },
          signal: AbortSignal.timeout(15_000)
        })
        if (res.ok) {
          const data = ((await res.json()) as { data?: unknown } | null)?.data
          if (data && typeof data === 'object') w.billed = billedFrom(data as Record<string, unknown>)
          else reason = 'the record came without data'
          break
        }
        reason = `HTTP ${res.status}`
        if (refused(res.status)) turnedAway = reason
        if (!passing(res.status)) break
      } catch (e) {
        reason = e instanceof Error ? e.message : String(e)
      }
    }
    if (w.billed) delete w.unread
    else w.unread = reason
  }
}
