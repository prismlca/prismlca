/**
 * The parts of a follower's briefing that come from its precedent: the `<start>` of a model that is a copy
 * of a released model, with the assumptions it inherited to check, and the `<precedent>` a model built new
 * reads beside its own data. Both say which model it is and how it came to be chosen, so the worker knows
 * what it learns from (and the record of the run says the same).
 *
 * Text a model reads, so English, and tested on a model before it changed.
 */
import type { Precedent, TaskStart } from './consistencyRecords'
import type { Briefing } from './runRecords'

const MAX_ITEMS = 30

/** The released model this one is a copy of, while it is still being built from it: nothing for a model that was handed
 *  in already (a work order, an outdated model, a revision), which is this product's own by then. */
export function copiedInProgress(b: Briefing): Precedent | undefined {
  if (b.start?.strategy !== 'copy' || b.work_order || b.outdated || b.revision) return undefined
  return b.start.precedent
}

function origin(p: Precedent): string {
  const who = p.product ? `the model of “${p.product}”` : 'a model'
  const how = p.state === 'accepted' ? 'accepted by a person' : 'a pilot a person released'
  return `“${p.database}”, ${who} in your family (${how}${p.near_duplicate ? '; a near duplicate of this product' : ''})`
}

function usedLines(p: Precedent): string[] {
  const used = (p.knowledge ?? []).slice(0, MAX_ITEMS)
  return used.length
    ? [
        'Knowledge entries it used:',
        ...used.map(
          (k) => `- ${k.id} v${k.version}: ${k.topic}${k.current ? '' : ' (corrected since: search again)'}`
        )
      ]
    : []
}

/** `<start>` for a model that began as a copy: what it is, and every inherited assumption to check. */
export function copyStartBlock(model: string, start: TaskStart): string {
  const p = start.precedent!
  const inherited = (p.assumptions ?? []).slice(0, MAX_ITEMS)
  return [
    '<start kind="copy">',
    `The model “${model}” is a copy of ${origin(p)}. It holds that model's processes, exchanges, parameters`,
    "and study. Adapt it to THIS product: check every amount, material and dataset against this product's",
    'data and change what differs; keep what holds. Processes and exchanges have new codes in the copy.',
    'Before you change anything, decide whether the copy is a fitting start. Go through its inputs from the',
    'background database (ingredients, materials, packaging, energy) and count how many this product needs',
    'replaced by a dataset for something else (another ingredient, material or packaging), not just given',
    'another amount. If that is more than half, discarding the copy is a legitimate start: call',
    'orchestration discard_copy with the reason, then build the model new with the copied model to read.',
    'The layout alone (reference, manufacturing, packaging, phase tags) does not make a copy fitting.',
    // Without this a worker updates the texts of what it edits, and leaves those of values that follow by formula.
    "Its texts are the copied model's too: process and exchange comments, parameter notes, goal, scope and",
    'limitations. From now on they speak about THIS product. Before the first review, read them all and rewrite',
    'what is not true of it: a size or amount, an ingredient, the packaging, a result or a range. The note of a',
    'parameter with a formula does not follow when its value changes. Leave a text that is true of both products',
    'as it is.',
    ...(inherited.length
      ? [
          'Assumptions it came with, each to check for this product (assume with adapts: the marker, or adapts',
          'with drop: true): the run does not finish while one stands unchanged.',
          ...inherited.map(
            (a) =>
              `- [${a.marker}] ${a.statement}${a.value != null ? ` Value: ${a.value}${a.unit ? ` ${a.unit}` : ''}.` : ''}`
          )
        ]
      : ['It came with no recorded assumptions.']),
    ...usedLines(p),
    '</start>'
  ].join('\n')
}

/** `<precedent>` for a model built new: the released model to read beside the product's own data. */
export function precedentBlock(start: TaskStart, brief: string): string {
  const p = start.precedent!
  const assumptions = (p.assumptions ?? []).slice(0, MAX_ITEMS)
  return [
    `<precedent database="${p.database}">`,
    `How ${origin(p)} is built: an example to learn from, not a template. This product's own data wins;`,
    "do not take a number from it where this product's data says something else.",
    brief.replace(/^# .*\n/, '').trim(),
    ...(assumptions.length ? ['Its assumptions:', ...assumptions.map((a) => `- ${a.statement}`)] : []),
    ...usedLines(p),
    ...(p.concerns?.length
      ? [
          'Concerns its worker gave the person who decides on it. In finish, name those that hold for your model too:',
          ...p.concerns.map((c) => `- ${c}`)
        ]
      : []),
    '</precedent>'
  ].join('\n')
}
