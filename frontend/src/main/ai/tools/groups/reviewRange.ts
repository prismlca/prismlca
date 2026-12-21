/**
 * The second, short review pass an unattended run can ask for (its policy's `reviewReference`): when a model's result
 * lies far outside the range published studies give for its kind of product, the reviewer reads the dossier, the
 * review it has just written and the range, and either quotes the cause in the model — appended to the review as one
 * finding that begins "Reference range:" — or nothing. The normal review never sees the range, so no other sentence of
 * a review can carry it to the builder; the builder gets what the policy attaches only with such a finding.
 *
 * The finding is the program's sentence, not the reviewer's: only what the reviewer quotes word for word from the
 * dossier goes into it, and the program says which way the result lies, never how far. So no figure of the range —
 * nor a distance that gives it away against the model's own result — reaches the builder, whatever the reviewer
 * writes beside its quotes.
 */
import type { ToolCtx } from '../context'

/** What a run's policy hands the review for one model, or null when its result needs no second look. */
export interface RangeCheck {
  /** The second pass's instructions. */
  system: string
  /** The second pass's input: the dossier and the review written from it, with the range. */
  dossier: (dossier: string, review: string) => string
  /** The finding's closing words: which way the result lies against the studies, never how far. */
  where: string
  /** What goes to the builder beside the finding, in the tool's answer. */
  attachment: string
}

/** Quotes kept from the second pass's line, at most. */
const MAX_QUOTES = 2
const QUOTE = /["“”„]([^"“”„\n]{6,300})["“”]/g

const plain = (s: string): string => s.replace(/\s+/g, ' ').trim().toLowerCase()

/** What the second pass quoted from `evidence` (the dossier and its review), word for word, or null when its line
 *  names no cause (NONE, or anything that is not such a line). */
export function rangeQuotes(text: string, evidence: string): string[] | null {
  const hay = plain(evidence)
  for (const raw of text.split('\n')) {
    const line = raw
      .replace(/\*\*/g, '')
      .replace(/^[\s>*#-]*(?:\[F\d+\][\s:]*)?/, '')
      .trim()
    const cause = /^Reference range:\s*(.*)$/i.exec(line)?.[1] ?? ''
    const quotes = [...cause.matchAll(QUOTE)]
      .map((m) => m[1].replace(/\s+/g, ' ').trim())
      .filter((q) => /[a-z]/i.test(q) && hay.includes(plain(q)))
    if (quotes.length) return [...new Set(quotes)].slice(0, MAX_QUOTES)
  }
  return null
}

/** The finding as the builder reads it: the quoted cause and the direction. */
export const rangeFinding = (quotes: string[], where: string): string =>
  `Reference range: compared with published studies of this kind of product, the reviewer points to ` +
  `${quotes.map((q) => `“${q}”`).join(' and ')} as the likely cause; ${where}.`

/** The review with the range's finding appended under the next free id, and what goes with it; the review as it
 *  was when there is no second look, it fails, or it quotes no cause from the dossier. */
export async function withRangePass(
  ctx: ToolCtx,
  db: string,
  dossier: string,
  review: string
): Promise<{ text: string; attachment?: string }> {
  if (!ctx.reviewReference || !ctx.review) return { text: review }
  const check = await ctx.reviewReference(db).catch(() => null)
  if (!check) return { text: review }
  // The first review is paid for and done: a second pass that breaks (its spending trips, the provider fails)
  // costs the finding, never the review.
  const second = await ctx
    .review({ dossier: check.dossier(dossier, review), system: check.system })
    .catch(() => null)
  const quotes = second?.outcome === 'ok' ? rangeQuotes(second.text, `${dossier}\n${review}`) : null
  if (!quotes) return { text: review }
  const n = Math.max(0, ...[...review.matchAll(/\[F(\d+)\]/g)].map((m) => Number(m[1]))) + 1
  return { text: `${review}\n\n[F${n}] ${rangeFinding(quotes, check.where)}`, attachment: check.attachment }
}
