/**
 * The family's literature range at a run's review: measured when the review runs — the model's lead result per kg,
 * l or counted unit beside the range at that basis (backend reference_routes.py `task_range`) — and the second, short
 * review pass it gets when the result lies more than a factor of two outside (ai/tools/groups/reviewRange.ts).
 *
 * The normal review never sees the range: everything a review writes goes to the worker, and a figure in any sentence
 * would hand it the target. The second pass reads the range as orientation, never as a target — published studies
 * draw their boundaries differently, and a sound model can lie outside it — and names a cause in the model or
 * nothing. Only with such a finding does the worker get the research's paragraph and the counted studies with their
 * addresses — appended by the program, never typed by a model — to read up on where it may search the web, and it
 * decides itself whether it matters. Supplier values and anchors go to neither: they only score.
 */
import type { RangeCheck } from '../ai/tools/groups/reviewRange'
import { computeMethods, referenceCandidates, type Transport } from './coreCalls'
import { references, type TaskRange } from './referenceRecords'
import type { JudgedStudy, LiteratureRange } from './referenceStudies'

/** How far outside the range a result has to lie before the range is worth a reviewer's look at all. */
export const LOOK_FACTOR = 2

const num = (n: number): string => {
  const a = Math.abs(n)
  return a >= 100 ? n.toFixed(0) : a >= 1 ? n.toPrecision(3).replace(/\.?0+$/, '') : n.toPrecision(2)
}

/** The family's range beside the model's lead result, or null when there is none to measure against. */
export async function rangeAtReview(
  api: Transport,
  taskId: string,
  database: string,
  lead: string[] | null
): Promise<TaskRange | null> {
  if (!lead?.length) return null
  const roots = (await referenceCandidates(api, database)).filter((c) => c.is_root)
  if (roots.length !== 1) return null
  const out = await computeMethods(api, database, roots[0].code, [lead])
  const r = out.results[0]
  if (!r || typeof r.score !== 'number' || !Number.isFinite(r.score)) return null
  const at = await references.taskRange(api, taskId, {
    method: lead,
    score: r.score,
    amount: 1,
    unit: roots[0].unit ?? '',
    resultUnit: r.unit ?? ''
  })
  return at.range && typeof at.built === 'number' ? at : null
}

/** A range's ends in words: both, or the one a range open on a side has. */
const span = (rng: LiteratureRange): string =>
  rng.low === null
    ? `at most ${num(rng.high ?? 0)}`
    : rng.high === null
      ? `at least ${num(rng.low)}`
      : `${num(rng.low)}–${num(rng.high)}`

/** Whether the result lies so far outside that the reviewer is shown the range. */
export const worthALook = (r: TaskRange): boolean =>
  r.other_sign === true || (typeof r.factor === 'number' && r.factor > LOOK_FACTOR)

/** A study as the reviewer reads it (its functional unit and boundary), or as the worker does: only what names it
 *  and where to read it — the agent's own words on it could carry a figure, and the worker builds, not aims. Its
 *  number is the one the research's paragraph cites, so a study that did not count leaves a gap rather than
 *  passing its number, and what the paragraph says of it, to the next one. */
const studyLine = (s: JudgedStudy, i: number, forWorker: boolean): string =>
  `[${s.number ?? i + 1}] ${s.citation}${s.year && !s.citation.includes(String(s.year)) ? ` (${s.year})` : ''}` +
  (forWorker
    ? s.address
      ? ` — ${s.address}`
      : ''
    : `${s.functional_unit ? `, per ${s.functional_unit}` : ''}${s.boundary ? `, ${s.boundary}` : ''}`)

/** The second pass's instructions: a cause in the model, quoted, or nothing. */
export const RANGE_CHECK_SYSTEM = `You check one life-cycle assessment model whose result lies far outside the range that published studies
give for its kind of product. You get the model's review dossier, the review already written from it, and the range
with the studies it comes from.

Published studies draw their boundaries differently, and a sound model can lie outside such a range. The distance
alone is no finding. Look for its cause IN THE MODEL: an amount, an input, a dataset, a unit or a conversion you can
quote from the dossier that looks wrong or doubtful for this product and would explain a result this far off. Inputs
that are plausible for this product are no cause, even when they make up most of the result. A cause the review
already names counts too: name it again here.

Answer with ONE line and nothing else:
Reference range: "<the cause, word for word as the dossier writes it>"
Quote the input, amount, dataset or unit that is the cause exactly as it stands in the dossier, in double quotes; two
quotes at most. Only your quotes are passed on, so put nothing else on the line.
When you find no such cause, answer with exactly: NONE`

/** The second pass's input: the dossier and its review, then the range. */
export function rangeDossier(r: TaskRange, dossier: string, review: string): string {
  const rng = r.range!
  const where = r.other_sign
    ? 'has the other sign than'
    : `lies a factor of ${num(r.factor ?? 0)} ${r.above ? 'above' : 'below'}`
  const studies = (r.studies ?? []).map((s, i) => `- ${studyLine(s, i, false)}`).join('\n')
  return [
    dossier,
    `THE REVIEW WRITTEN FROM IT:\n${review}`,
    [
      'THE LITERATURE RANGE — found before the run by a research agent; the program built it from the studies it could ' +
        'check:',
      `- Per ${rng.basis} of product: ${span(rng)} ${rng.unit}, from ${rng.n} comparable ` +
        `${rng.n === 1 ? 'study' : 'studies'}.` +
        (rng.approx
          ? ' Some of them draw their boundary wider (they bound it from above) or narrower (from below) than the ' +
            "model's, so it is a rough bracket."
          : ''),
      `- This model's result, computed by the program: ${num(r.built!)} ${rng.unit} per ${rng.basis}. It ${where} the range.`,
      r.paragraph ? `- What the studies cover: ${r.paragraph}` : '',
      studies ? `- The studies:\n${studies}` : ''
    ]
      .filter(Boolean)
      .join('\n')
  ].join('\n\n')
}

/** Which way the result lies, in words: the builder reads no distance, as one would give the range away against
 *  the model's own result. */
export function whereItLies(r: TaskRange): string {
  if (r.other_sign) return 'the result has the other sign than what those studies give'
  return `the result lies far ${r.above ? 'above' : 'below'} what those studies give`
}

/** The research's paragraph as the builder may read it: a sentence with a figure in it is left out — the range is in
 *  no sentence of the paragraph by the research's instructions, and this makes sure of it. Study numbers ([1]) and
 *  years do not count as figures. */
export function figureFree(paragraph: string): string {
  return (paragraph.match(/[^.!?]+[.!?]*/g) ?? [])
    .filter((s) => !/\d/.test(s.replace(/\[\d+\]/g, '').replace(/\b(?:19|20)\d{2}\b/g, '')))
    .join('')
    .trim()
}

/** The run's second look at one model (ai/tools/groups/reviewRange.ts): null unless its family has a range that fits
 *  the run's profile and the model's result lies more than LOOK_FACTOR outside it. */
export function rangeCheck(
  api: Transport,
  taskId: string,
  lead: string[] | null,
  canSearch: boolean
): (database: string) => Promise<RangeCheck | null> {
  return async (database) => {
    const r = await rangeAtReview(api, taskId, database, lead)
    if (!r || !worthALook(r)) return null
    return {
      system: RANGE_CHECK_SYSTEM,
      dossier: (dossier, review) => rangeDossier(r, dossier, review),
      where: whereItLies(r),
      attachment: workerAttachment(r, canSearch)
    }
  }
}

/** What the worker gets beside a "Reference range:" finding: the research's paragraph and its studies with their
 *  addresses, and whether it can read up on them. */
export function workerAttachment(r: TaskRange, canSearch: boolean): string {
  const studies = (r.studies ?? []).map((s, i) => `- ${studyLine(s, i, true)}`).join('\n')
  return [
    'ABOUT THE "Reference range:" FINDING — what the research before the run found for this kind of product, for you ' +
      'to judge, not to aim at:',
    figureFree(r.paragraph ?? ''),
    studies,
    canSearch
      ? 'You may open these studies with your web search to see what they include. Decide yourself whether the ' +
        'difference points to something to change in the model; a model that differs from published studies for a ' +
        'reason you can state is not wrong.'
      : 'You cannot search the web in this run. Decide from the model alone whether the finding points to something ' +
        'to change; a model that differs from published studies for a reason you can state is not wrong.',
    'Resolve the finding by the cause it names: fixed when you corrected that cause, rejected when it is sound. ' +
      'Where the result then lies against the studies decides nothing; never change a value to move it toward them.'
  ]
    .filter(Boolean)
    .join('\n')
}
