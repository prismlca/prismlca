/**
 * How `get_process_details` answers a batch of codes (`codes`).
 *
 * Each code is settled on its own — one bad code must not take the other answers with it. But a batch in
 * which EVERY code failed is a failed call, not an `ok` one carrying a list of errors (V470): one run sent
 * its `database` key mangled four times, read "ok" each time and gave up, while the same slip in the
 * single-code path came back as an error naming the key the tool does not have. A whole failure therefore
 * throws, and the executor reports it like any failed call — with that same note on unknown keys. A partial
 * failure keeps its answers and carries the note itself.
 *
 * And a partial failure is counted, in front of the answers: `total`, `read`, `failed` and the codes that
 * were not read. The failed code used to be one entry among the datasets, each of them thousands of
 * characters long — a run read four of five, never noticed the fifth, and built without the dataset it had
 * meant to check. The counters use the names of the writing tools' batch answer, so the run's trace counts
 * the call as partly failed the same way.
 *
 * An external agent gets a long batch in parts (`budget`). Its client cuts whatever it cannot hold, by
 * itself and blind to the structure: Codex shortens a result above about 10,000 tokens, Claude Code moves
 * one above 50,000 characters into a file the model has to read in further steps. Measured: the summaries
 * of all 27 background datasets of one model came to about 143,000 characters in one answer, and the model
 * saw the first seven. So each dataset comes whole or waits for the next call; every requested code keeps
 * its entry under `results` — a script that prints only `results` still sees which ones are missing — and
 * `next_codes` is what the next call asks for. What waits costs room too, so one call of an external agent
 * carries a bounded number of codes. The chat is not paged here: its own result budget (resultBudget.ts)
 * is sized to the chat model's context and already cuts a batch by whole entries.
 */
import { S } from '../format'

export type DetailsItem = { code: string; error?: string } & Record<string, unknown>

/**
 * Characters one answer to an external agent may carry: the figure `report_read` holds each of its
 * answers to (ANSWER_CHARS in engine/report_reading.py), sized for the tightest client — Codex, which
 * shortens a result above about 10,000 tokens. A test keeps the two equal.
 */
export const EXTERNAL_ANSWER_CHARS = 26_000

/**
 * Codes one call of an external agent may carry. A code that waits still costs its stub under `results`
 * and its place in `next_codes` — about a hundred characters — and a failed one its reason: at fifty that
 * is a fifth of one answer, and beyond it the list of what waits would crowd out the datasets it is for.
 * It also bounds the one answer that may run over the budget (see `waiting`).
 */
export const EXTERNAL_MAX_CODES = 50

/** The answer, and the datasets it carries — what the run may count as opened. */
export interface DetailsAnswer {
  text: string
  delivered: DetailsItem[]
}

const failedItem = (r: DetailsItem): boolean => typeof r.error === 'string'
const waitingEntry = (r: DetailsItem): Record<string, unknown> => ({ code: r.code, deferred: true })

/**
 * Read every code of a batch, each settled on its own — one bad code must not take the other answers with
 * it — and answer. `external`: the call comes from an external agent, held to EXTERNAL_MAX_CODES codes and
 * its answer to EXTERNAL_ANSWER_CHARS.
 */
export async function readBatch(
  codes: string[],
  read: (code: string) => Promise<Record<string, unknown>>,
  args: Record<string, unknown>,
  known: string[],
  external: boolean
): Promise<DetailsAnswer> {
  if (external && codes.length > EXTERNAL_MAX_CODES)
    throw new Error(
      `${codes.length} codes in one call, and this tool takes at most ${EXTERNAL_MAX_CODES} here: one answer ` +
        `holds about ${EXTERNAL_ANSWER_CHARS.toLocaleString('en-US')} characters, so ${EXTERNAL_MAX_CODES} ` +
        'datasets already come in several answers. Ask for the ones you need first, at most ' +
        `${EXTERNAL_MAX_CODES}, and for the rest in a later call.`
    )
  const results = await Promise.all(
    codes.map(async (code): Promise<DetailsItem> => {
      try {
        return { code, ...(await read(code)) }
      } catch (e) {
        return { code, error: e instanceof Error ? e.message : String(e) }
      }
    })
  )
  return detailsBatch(results, args, known, external ? EXTERNAL_ANSWER_CHARS : undefined)
}

/**
 * The batch answer, or a throw when no code could be read. `known` = the tool's parameter names; `budget`
 * = the characters one answer may carry (external agents only), past which datasets wait for the next call.
 */
export function detailsBatch(
  results: DetailsItem[],
  args: Record<string, unknown>,
  known: string[],
  budget?: number
): DetailsAnswer {
  const failed = results.filter(failedItem)
  if (results.length && failed.length === results.length)
    throw new Error(
      `None of the ${results.length} codes could be read. ` +
        failed.map((r) => `${r.code}: ${r.error}`).join(' | ')
    )
  const stray = Object.keys(args).filter((k) => !known.includes(k))
  const build = (later: Set<number>): DetailsAnswer => ({
    text: answerText(results, later, args, stray, known),
    delivered: results.filter((r, i) => !failedItem(r) && !later.has(i))
  })
  const whole = build(new Set())
  if (budget == null || whole.text.length <= budget) return whole
  return build(waiting(results, budget, (later) => answerText(results, later, args, stray, known)))
}

/**
 * Which datasets wait for the next call. In request order, a dataset comes when the whole answer still
 * fits with it — measured on the answer itself, stubs, `next_codes` and note included — so a smaller one
 * may take the room a larger one before it left. A failure always comes: it is short, and it must be told.
 *
 * When no dataset fits beside what waits — each is nearly an answer long on its own — the smallest comes
 * anyway: the next call gets further, and no round is spent on an answer that carries nothing and asks
 * for fewer codes. Only then does an answer run over the budget, and only by the list of what waits, which
 * EXTERNAL_MAX_CODES keeps to about 5,500 characters — well inside the room between the budget and where
 * the tightest client starts cutting (about 38,000 characters). A dataset over the budget on its own is as
 * long as it is, as it always was for a single code.
 */
function waiting(results: DetailsItem[], budget: number, text: (later: Set<number>) => string): Set<number> {
  const datasets = results.flatMap((r, i) => (failedItem(r) ? [] : [i]))
  const later = new Set(datasets)
  for (const i of datasets) {
    later.delete(i)
    if (text(later).length > budget) later.add(i)
  }
  if (later.size === datasets.length) {
    const size = (i: number): number => S(results[i]).length
    later.delete(datasets.reduce((a, b) => (size(b) < size(a) ? b : a)))
  }
  return later
}

function answerText(
  results: DetailsItem[],
  later: Set<number>,
  args: Record<string, unknown>,
  stray: string[],
  known: string[]
): string {
  const failed = results.filter(failedItem)
  const next = results.filter((_, i) => later.has(i)).map((r) => r.code)
  const read = results.length - failed.length - next.length
  const notes: string[] = []
  if (failed.length)
    notes.push(
      `${read} of ${results.length} read — ${failed.length} could not be: ` +
        `${failed.map((r) => r.code).join(', ')}. Each has its reason in its entry under "results"; ` +
        'read it again with the corrected code before you rely on that dataset.' +
        (stray.length
          ? ` This tool has no ${stray.map((k) => `"${k}"`).join(', ')} — it takes ` +
            `${known.map((k) => `"${k}"`).join(', ')}.`
          : '')
    )
  if (next.length)
    notes.push(
      `This answer carries ${read} of the ${results.length} datasets whole. The other ${next.length} would ` +
        'have made it longer than one answer may be here, so they wait for your next call — nothing is ' +
        'wrong with them, and their entries under "results" say "deferred". Read them with the same call ' +
        'again (same database and options) with "codes" set to "next_codes".' +
        (args.summary === true
          ? ''
          : ' When unit, sign and the biggest inputs are all you need, summary=true fits many more in one answer.')
    )
  return S({
    total: results.length,
    read,
    failed: failed.length,
    ...(failed.length ? { not_read: failed.map((r) => r.code) } : {}),
    ...(next.length ? { deferred: next.length, next_codes: next } : {}),
    ...(notes.length ? { hint: notes.join(' ') } : {}),
    results: results.map((r, i) => (later.has(i) ? waitingEntry(r) : r))
  })
}
