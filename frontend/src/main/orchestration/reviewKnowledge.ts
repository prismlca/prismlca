/**
 * The check of the knowledge entries a batch-built model's builder wrote, done in the same request as the review of
 * the model and kept apart from it. An entry is a rule for other products, in force the moment it is written: one
 * that departs from what the run's profile settled carries the mistake into every product it covers, and the review
 * of the model alone never sees it.
 *
 * Two answers, one request: the reviewer reviews the model first, as if the entries were not there, and lists the
 * entries that break a setting (reviewFrame.ts) under a heading of its own. `splitReview` takes that part off again,
 * so the review on record, its findings and their ids stay the model's.
 *
 * Only a broken setting counts. Whether an estimate or a stand-in dataset is a good one is judged where it is used,
 * in the model: asked for an opinion on entries, a reviewer objects to right ones too.
 *
 * Text a model reads, so English, and tested on a model before it changed — with entries that follow the settings,
 * which must stay unlisted.
 */
import { entryLine } from './knowledgeLines'

const HEADING = 'KNOWLEDGE ENTRIES'

/** The dossier's last section, about the entries the builder wrote; empty when it wrote none. */
export function writtenEntries(entries: ReadonlyArray<Record<string, unknown>>): string {
  if (!entries.length) return ''
  return [
    'A SECOND, SEPARATE TASK, AFTER THE REVIEW: the builder of this model also wrote the entries below into the ' +
      'knowledge base of the run, as instructions for whoever builds the other products.',
    ...entries.map((e) => `- ${entryLine(e)}`),
    'Write the review of the model first, complete, exactly as you would without this section: the entries are no ' +
      'evidence about the model, so no [F…] finding is about an entry, cites one or compares the model with one.',
    `Then write the line "${HEADING}" and under it only the entries that BREAK a setting of the run: following the ` +
      'entry to the letter would make another product of this run depart from a setting tagged [S…] above. One line ' +
      'each, in this form and nothing more:',
    '[K-…] breaks [S…]: "the words of the entry that do it"',
    'The test is whether you can name the setting and quote the words that contradict it. If you cannot, the entry ' +
      'is not listed, whatever else you think of it: a rough estimate, a stand-in dataset, a figure that differs ' +
      'from the model, a result quoted from one model or a missing caveat breaks no setting. Nor does an entry that ' +
      'would be wrong only under other settings than this run has. If no entry breaks a setting, which is the ' +
      'usual case, write "none" under the line.'
  ].join('\n')
}

/** An entry the reviewer says breaks a setting: its id, the setting's tag, and the entry's words it quotes. */
export interface BrokenEntry {
  id: string
  tag: string
  words: string
}

export interface SplitReview {
  /** The review of the model alone. A finding the reviewer wrote below the heading stays with it. */
  review: string
  /** The entries listed under the heading. */
  entries: BrokenEntry[]
  /** The reviewer came to the entries with nothing about the model left to say below: the review is whole, even
   *  when the answer was cut short after it. */
  reviewDone: boolean
  /** Everything under the heading reads as the answer asked for. Without it, an entry not listed is not cleared. */
  answered: boolean
}

/** The answer in its two parts. */
export function splitReview(text: string): SplitReview {
  const lines = text.split('\n')
  const at = lines.map((l) => bare(l).toUpperCase()).lastIndexOf(HEADING)
  if (at < 0) return { review: text, entries: [], reviewDone: false, answered: false }
  const entries: BrokenEntry[] = []
  const below: string[] = []
  for (const line of lines.slice(at + 1)) {
    const m = /^\[(K-\d+)\][\s*_]*breaks[\s*_]*\[(S\d+)\][\s*_:]*(.*)$/i.exec(bare(line))
    if (m) entries.push({ id: m[1].toUpperCase(), tag: m[2].toUpperCase(), words: unquoted(m[3]) })
    else if (bare(line)) below.push(line)
  }
  const kept = below.some((l) => /\[F\d+\]/.test(l)) ? below : []
  const none = below.length === 1 && /^none\.?$/i.test(bare(below[0]))
  const review = [...lines.slice(0, at), ...kept].join('\n')
  return {
    review: review.replace(/(\n\s*-{3,})?\s*$/, ''),
    entries,
    reviewDone: !kept.length,
    answered: entries.length ? !below.length : none
  }
}

/** A line without its markup: bullets, heading marks, bold, a closing colon. */
const bare = (line: string): string => line.replace(/^[\s>#*_-]+|[\s*_:]+$/g, '')
const unquoted = (words: string): string => words.replace(/^["“”„\s]+|["“”\s]+$/g, '')
