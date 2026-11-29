/**
 * What a revision will roughly cost, said before it runs ("Revise…" in the chapter editor).
 *
 * Priced from what will actually be sent: the writer's system prompt and brief as `writerSystem` and
 * `writerUser` build them, the second reader's brief as the backend gives it, at the two models'
 * prices. What cannot be known in advance is how the conversation goes — a lookup, a refused answer, a
 * reader who raises points — so the answer is a range from one answer and one reading to the usual round
 * beyond that, and the run's spend ceiling stays the hard bound (writer/costGuard.ts).
 */
import type { Lookup, RevisionEstimate } from '../../../shared/ipc'
import type { WriteBrief } from './brief'
import { writerSystem, writerUser } from './messages'
import { READER_SYSTEM, readerBrief, type ReviewBrief } from './reviewer'

/** $ per million tokens. */
export type Price = { input: number; output: number }

/** Characters per token across placeholders, JSON and prose. On the low side on purpose: an estimate
 *  that comes in under the bill is the one that disappoints. */
const CHARS_PER_TOKEN = 3.5
/** Tokens an answer costs beyond the text it changes: reasoning, the JSON around the replacements. */
const ANSWER_EXTRA = 800
/** Tokens one reading comes to: the points, their quotes and the questions. */
const READING = 1200
/** Tokens of the turn that hands the writer the reader's points. */
const POINTS_TURN = 500

/** Dollars, from one answer and one reading (`low`) to the usual round after them (`typical`). */
export interface Cost {
  low: number
  typical: number
}

/**
 * The arithmetic. A revision answers in replacements, so the writer's answer is put at half the
 * chapter; the usual round is the writer answering the reader's points and the reader reading once more,
 * each with the chapter it saw added to its conversation. Cache discounts are left out, again so that
 * the estimate errs high.
 */
export function revisionCost(o: {
  /** Characters the writer is sent: system prompt and brief. */
  writerPrompt: number
  /** Characters the reader is sent: its system prompt and brief. */
  readerPrompt: number
  /** Characters of the chapter as it stands. */
  chapter: number
  writer: Price
  reader: Price
}): Cost {
  const tokens = (chars: number): number => chars / CHARS_PER_TOKEN
  const call = (price: Price, input: number, output: number): number =>
    (input * price.input + output * price.output) / 1_000_000
  const chapter = tokens(o.chapter)
  const answer = chapter / 2 + ANSWER_EXTRA
  const low = call(o.writer, tokens(o.writerPrompt), answer) + call(o.reader, tokens(o.readerPrompt), READING)
  const reply = call(o.writer, tokens(o.writerPrompt) + chapter + POINTS_TURN, answer)
  const again = call(o.reader, tokens(o.readerPrompt) + chapter + READING, READING)
  return { low, typical: low + reply + again }
}

/**
 * Size both prompts and price them. The reader's brief is asked of the backend (free, no model); when
 * that fails the reader is priced as if it were sent what the writer is, which is close — both carry the
 * assignment, the study and the facts.
 */
export async function estimateRevision(o: {
  brief: WriteBrief
  writer: string
  reader: string
  /** The writer may look things up and, for a literature chapter, search the web. */
  lookups: boolean
  literature: boolean
  reviewPath: string
  api: (method: string, path: string, body?: unknown) => Promise<unknown>
  prices: (ids: string[]) => Promise<Record<string, Price | null | undefined>>
  /** A model's name as the pickers show it. */
  label: (id: string) => string
  ceiling: number
}): Promise<RevisionEstimate> {
  const chapter = o.brief.update?.text ?? ''
  const writerPrompt = writerSystem(o.brief, o.lookups, o.literature).length + writerUser(o.brief).length
  let readerPrompt = writerPrompt
  try {
    const lookups: Lookup[] = o.brief.update?.lookups ?? []
    const review = (await o.api('POST', o.reviewPath, {
      text: chapter,
      lookups,
      snapshot_id: o.brief.snapshot_id
    })) as ReviewBrief
    readerPrompt = READER_SYSTEM.length + readerBrief(review, lookups, []).length
  } catch {
    // priced like the writer's, as said above
  }
  const prices = await o
    .prices([...new Set([o.writer, o.reader])])
    .catch(() => ({}) as Record<string, Price | null | undefined>)
  const unpriced = [...new Set([o.writer, o.reader])].filter((id) => !prices[id])
  const writer = prices[o.writer]
  const reader = prices[o.reader]
  return {
    writer: o.label(o.writer),
    reader: o.label(o.reader),
    cost:
      writer && reader
        ? revisionCost({ writerPrompt, readerPrompt, chapter: chapter.length, writer, reader })
        : null,
    unpriced: unpriced.map(o.label),
    ceiling: o.ceiling
  }
}
