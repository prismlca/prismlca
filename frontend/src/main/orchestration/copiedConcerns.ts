/**
 * The concerns about the model a follower's model was copied from: the worker reads them at its start and says of
 * each in its finish whether it holds for the copy too. Without this a doubt that applies to a whole family stood at
 * its first model only. What it answers is kept with the finish, for the person who decides on the model.
 *
 * It never holds a model up and never asks for a concern where there is none: a finish that leaves an answer out is
 * asked for it once, and the next one goes through, with the concern on record as unanswered.
 *
 * One per attempt. Text a model reads, so English, and tested on a model before it changed.
 */
export const CONCERN_RESULTS = ['holds', 'settled'] as const

export interface CopiedConcern {
  concern: string
  result: (typeof CONCERN_RESULTS)[number] | 'unanswered'
  reason: string
}

const MAX_REASON = 1000
const numbered = (concerns: readonly string[]): string[] => concerns.map((c, i) => `${i + 1}. ${c}`)

/** `<copied_concerns>`: what the copied model's worker doubted, and how each is answered; none without any. */
export function copiedConcernsBlock(concerns: readonly string[] | undefined): string[] {
  if (!concerns?.length) return []
  return [
    '<copied_concerns>',
    'Your model started as a copy. These are the concerns the worker of the copied model gave the person who decides',
    'on that model; its figures are for that model:',
    ...numbered(concerns),
    'When your model is complete, check each against it and answer every one in finish, copied_concerns:',
    '[{n, result, reason}]:',
    '- "holds": your model has the same weakness, because it kept the dataset, value or reading in doubt, or its own',
    '  data leave the same question open. Then name it in concerns as well, in words that are true of THIS product;',
    '  give a figure only if you calculated it for this model.',
    '- "settled": it does not apply to your model. reason says what is different here: the input is not in this',
    '  product, you used another dataset, or its data answer the question. That a person released the copied model,',
    '  that the family does it this way, or that an assumption records it does not settle a concern.',
    'Do not keep a concern only because it stands here: where it does not apply, "settled" is the right answer.',
    '</copied_concerns>'
  ]
}

const text = (v: unknown): string => (typeof v === 'string' ? v.trim() : '')

export class CopiedConcerns {
  private asked = false

  constructor(private concerns: readonly string[]) {}

  /** The copy was discarded: the model holds nothing of the other any more. */
  lift(): void {
    this.concerns = []
  }

  /** What a finish is answered instead of being recorded: the concerns it gave no usable answer to. Null when there
   *  is none, and after it has asked once. */
  unanswered(raw: unknown, named: readonly string[]): string | null {
    if (this.asked) return null
    const answers = this.answers(raw)
    const open = answers.flatMap((a, i) => (a.result === 'unanswered' ? [`${i + 1}. ${a.concern}`] : []))
    const unnamed = !named.length && answers.some((a) => a.result === 'holds')
    if (!open.length && !unnamed) return null
    this.asked = true
    return [
      'Not finished yet.',
      ...(open.length
        ? [
            'These concerns about the model yours was copied from have no answer:',
            ...open,
            'Say of each in copied_concerns: [{n, result, reason}] whether it "holds" for your model too, or is ' +
              '"settled", with what is different here as the reason.'
          ]
        : []),
      ...(unnamed
        ? [
            'You say that a concern of the copied model holds for yours, and concerns is empty: name it there, in ' +
              'words that are true of this product.'
          ]
        : []),
      'Then call finish again with everything else as before. Your model needs no change and no new review for this.'
    ].join('\n')
  }

  /** Every concern with its answer, for the record; one without a usable answer as unanswered. */
  answers(raw: unknown): CopiedConcern[] {
    const given = new Map<number, Pick<CopiedConcern, 'result' | 'reason'>>()
    for (const a of Array.isArray(raw) ? raw : []) {
      const { n, result, reason } = (a ?? {}) as Record<string, unknown>
      const why = text(reason).slice(0, MAX_REASON)
      if (result === 'holds' || (result === 'settled' && why)) given.set(Number(n), { result, reason: why })
    }
    return this.concerns.map((concern, i) => ({
      concern,
      ...(given.get(i + 1) ?? { result: 'unanswered' as const, reason: '' })
    }))
  }
}
