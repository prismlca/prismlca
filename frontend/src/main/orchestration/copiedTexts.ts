/**
 * The sentences a copied model still has word for word from its original, shown to its worker once, before the
 * model's first review. The briefing asks for all texts to be rewritten where they are not true of the product
 * (precedentBriefing.ts); a worker does that from memory of what it read many rounds ago, and misses single words:
 * a "bottle" on a refill pouch, a fragrance this product does not name. The list holds only what is still
 * unchanged, at the moment the worker believes it is done.
 *
 * The answer takes the place of the review, which then runs on the next call. Once per attempt, and not after a
 * review of this chat: by then the worker has been through them, and a sentence it left is one it judged true.
 *
 * Text a model reads, so English, and tested on a model before it changed — with sentences true of both products,
 * which must stay.
 */
import type { ToolCtx } from '../ai/tools/context'
import { previousReviewOf } from '../ai/tools/groups/reviewHistory'
import { precedents, type CopiedText } from './consistencyRecords'
import { reviewLog, type Transport } from './coreCalls'

const where = (t: CopiedText): string => {
  if (t.kind === 'parameter') return `parameter ${t.name}`
  if (t.kind === 'study') return `study, ${t.name}`
  if (t.kind === 'process') return `process “${t.name}” (code ${t.code})`
  return `input “${t.name}” of process “${t.process}” (code ${t.code}, exchange ${t.exchange})`
}

/** Longest quote of one sentence and of the sentences of one line: a place with more gets several lines. */
const SENTENCE_LENGTH = 600
const LINE_LENGTH = 4_000

interface Line {
  text: string
  sentences: number
}

const quoted = (sentence: string): string =>
  sentence.length > SENTENCE_LENGTH ? `“${sentence.slice(0, SENTENCE_LENGTH)}…”` : `“${sentence}”`

function linesOf(t: CopiedText): Line[] {
  const lines: Line[] = []
  for (const quote of t.sentences.map(quoted)) {
    const last = lines.at(-1)
    if (last && last.text.length + quote.length < LINE_LENGTH) {
      last.text += ` ${quote}`
      last.sentences++
    } else lines.push({ text: `- ${where(t)}: ${quote}`, sentences: 1 })
  }
  return lines
}

/** The longest list one answer carries. A tool answer is cut at 30,000 characters (ai/resultBudget.ts), and what is
 *  cut off a list that comes once would never be read. */
export const PART_LENGTH = 20_000
/** No more parts than this: each is a call with the same arguments, and the review after them must still be within
 *  the three the session allows (ai/toolGuards.ts, REPEAT_LIMIT). What is left over is said, not listed. */
export const MAX_PARTS = 2

const count = (lines: Line[]): number => lines.reduce((n, l) => n + l.sentences, 0)

/** The answers the worker reads instead of a review: one, or several when the list is long. */
export function copiedTextsNotices(original: string, texts: CopiedText[]): string[] {
  const all: Line[][] = [[]]
  let length = 0
  for (const line of texts.flatMap(linesOf)) {
    const size = JSON.stringify(line.text).length // as the answer carries it, quotes escaped
    if (length && length + size > PART_LENGTH) {
      all.push([])
      length = 0
    }
    all.at(-1)!.push(line)
    length += size
  }
  const parts = all.slice(0, MAX_PARTS)
  const unlisted = count(all.slice(MAX_PARTS).flat())
  return parts.map((lines, i) =>
    [
      `Not reviewed yet, and nothing was spent. ${count(all.flat())} sentence(s) of this model still stand word for word as in`,
      `“${original}”, the model it was copied from. Hold each against THIS product's data, word by word:`,
      '- It names something this product does not have, or not like that (a size or amount, an ingredient or',
      '  fragrance, a kind of packaging, a use, a result): rewrite that sentence and keep the rest of its text.',
      '- It is true of both products: leave it exactly as it is. Most are; do not reword them.',
      i < parts.length - 1
        ? `This is part ${i + 1} of ${parts.length}, and it comes once. When you are through it, call review_model again ` +
          'with the same arguments: the next part comes then.'
        : `${parts.length > 1 ? 'This is the last part' : 'This list comes once'}. When you are through it, call ` +
          'review_model again with the same arguments: it runs then.',
      ...(unlisted && i === parts.length - 1
        ? [
            `${unlisted} more are not listed: read the model's other comments and notes yourself for the same.`
          ]
        : []),
      '',
      ...lines.map((l) => l.text)
    ].join('\n')
  )
}

/** Before a review: the list's next part, or null when there is none to show (not a copy, nothing left unchanged,
 *  shown already, or reviewed before in this chat). A part the model has not read comes again: one given in the
 *  same reply, or in a round whose answers the loop dropped to fit the context. */
export function copiedTextsFirst(api: Transport, taskId: string): NonNullable<ToolCtx['beforeReview']> {
  let parts: string[] | null = null
  let next = 0
  let givenIn: number | undefined
  return async (database, { chatId, round, unreadRounds }) => {
    if (!parts) {
      const { original, texts } = await precedents.copiedTexts(api, taskId)
      const reviewed = !original || !texts.length || previousReviewOf(await reviewLog(api, database), chatId)
      parts = reviewed ? [] : copiedTextsNotices(original, texts)
    }
    const unread = givenIn !== undefined && (givenIn === round || unreadRounds?.includes(givenIn))
    if (unread) next--
    givenIn = next < parts.length ? round : undefined
    return parts[next++] ?? null
  }
}
