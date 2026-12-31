/**
 * What the worker of a pilot sent back before its family's release is told: the person's note, the knowledge entries
 * that changed since the model used them, and how far it may change the model for either (backend pilot_revision.py).
 *
 * Text a model reads, so English, and tested on a model before it changed.
 */
import { entryLine } from './knowledgeLines'

/** An entry the model used at a version that no longer holds, with how it reads now. */
export interface ChangedEntry extends Record<string, unknown> {
  id: string
  version: number
  /** The version the model used, what it said, and what the worker noted on its use. */
  used: number
  was: string | null
  how: string | null
  /** Why it was withdrawn; null for one that was corrected. */
  withdrawn: string | null
}

export interface Revision {
  /** What the person asked for; null: only bring the model up to date with its changed entries. */
  note: string | null
  /** The task's last attempt when it was sent back, and what the task had cost: the revision counts from there. */
  after: number
  spent: number
  /** Whether the model had been handed in complete. */
  complete: boolean
  entries: ChangedEntry[]
}

/** `<revision>`: what a person asked for. `knowledge`: the worker may correct the knowledge base. */
export function revisionBlock(r: Revision, knowledge: boolean): string {
  const lines = ['<revision>']
  if (r.note)
    lines.push(
      'A person looked at this model and sent it back to you before the other products of its family are built from it.',
      `Their note: ${r.note}`,
      'Do what the note asks, in this model, together with what follows from it (a changed material changes its',
      'transport, waste treatment and comments too).',
      'The note does not override the product data, the profile or the fixed rules above. Where it contradicts one of',
      'them, leave that part of the model as it is, say in finish what contradicts what, and do the rest of the note.'
    )
  else
    lines.push(
      'A person sent this model back to you to bring it up to date: knowledge entries it uses have changed since it',
      'was built (<changed_entries> below). They asked for nothing else.'
    )
  lines.push(
    r.complete
      ? 'Everything else in the model stays as it is: no rebuilding, no tidying, no datasets swapped beyond what this needs.'
      : 'The model was never completed: complete it as <done_when> says, and keep what is already there and right.'
  )
  if (r.complete)
    lines.push(
      'One exception: something else that is plainly wrong (it contradicts the product data, the profile or a fixed rule,',
      'or a figure is miscalculated), whether you see it yourself or review_model finds it. Correct that and name it in',
      'finish. Any other finding on a part this does not touch: reject it or leave it open, with the reason.'
    )
  if (r.note && knowledge)
    lines.push(
      'If the note shows that a knowledge entry is wrong for the products it is for, correct the entry too',
      '(knowledge_replace): the products built next read it. An entry that only does not fit this product stays as it is.'
    )
  lines.push(
    r.note
      ? 'Begin the summary in finish with what you changed for the note, point by point, and what you did not do and why:'
      : 'Begin the summary in finish with what changed in the model and what stayed:',
    'the person reads it before they release the family.',
    '</revision>'
  )
  return lines.join('\n')
}

function changedLine(e: ChangedEntry): string[] {
  const used = `your model used v${e.used}${e.how ? ` (${e.how})` : ''}: ${e.was ?? '(its text is gone)'}`
  return e.withdrawn !== null
    ? [
        `- ${e.id} (v${e.version}) ${String(e.topic ?? '')} was withdrawn. Why: ${e.withdrawn}`,
        `  Before, ${used}`
      ]
    : [`- ${entryLine(e)}`, `  Before, ${used}`]
}

/** `<changed_entries>`: each entry as the model used it and as it stands, and how it is answered. */
export function changedEntriesBlock(entries: ChangedEntry[]): string {
  return [
    '<changed_entries>',
    'Knowledge entries your model uses that were corrected or withdrawn since:',
    ...entries.flatMap(changedLine),
    'For each, read it as it stands now and its scope, then compare it with the model and the product data:',
    '- It still holds for this product: change the model where it now says something else, call apply with its present',
    '  version, and answer "applied" ("satisfied" when nothing in the model had to change).',
    '- It was withdrawn, or no longer holds for this product: the model must not rest on it any more. Decide what rested',
    '  on it anew, from the product data, another entry, or an assumption you record with assume; the value may come out',
    '  the same, on its new basis. Do not apply the entry. Answer "not_applicable" and say what the model rests on now.',
    '- You cannot settle it: leave that part of the model as it is and answer "unclear" with the reason. The model then',
    '  stays outdated and a person decides.',
    'Answer every entry in finish: knowledge: [{id, version, result, reason}], with the version you see here, or the new',
    'one if you corrected the entry yourself.',
    '</changed_entries>'
  ].join('\n')
}

/** `<changed_entries>` for a work order: what its model being outdated comes from, when it comes from the knowledge
 *  base. The order may be about something else, so an entry is taken up only where the order asks for it. */
export function orderEntriesBlock(entries: ChangedEntry[]): string {
  return [
    '<changed_entries>',
    'Knowledge entries this model uses that were corrected or withdrawn since; the model counts as outdated until each',
    'is settled:',
    ...entries.flatMap(changedLine),
    'If the work order asks to bring the model up to date, or is about one of these entries, settle it: read it as it',
    'stands now and its scope, then compare it with the model and the product data. Otherwise leave it and do not',
    'answer it.',
    '- It holds for this product: change the model where it now says something else, call apply with its present version,',
    '  and answer "applied" ("satisfied" when nothing in the model had to change).',
    '- It never concerned this product, was withdrawn, or no longer holds for it: do not apply it. What rested on it in the',
    '  model gets its basis from the product data, another entry, or an assumption you record with assume; what never',
    '  did stays as it is. Answer "not_applicable" and say why: the model is then no longer outdated for it.',
    '- You cannot settle it: leave that part of the model as it is and answer "unclear" with the reason.',
    'Answers go into finish: knowledge: [{id, version, result, reason}], with the version you see here.',
    '</changed_entries>'
  ].join('\n')
}
