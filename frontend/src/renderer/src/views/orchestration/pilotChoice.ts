/**
 * The pilots a person chooses in the start dialog, as the run takes them: per changed family its products in the
 * order they are built (backend pilot_choice.py). A family put back to what the program suggests is no choice
 * any more, so the list names only what a person changed.
 */
import type { ChoosableFamily, PilotChoice, RunPreview } from '../../../../shared/orchestration'

/** A family's pilots as the preview has them, first the one built first. */
export const pilotsOf = (preview: RunPreview, family: string): string[] =>
  (preview.pilots ?? []).filter((p) => p.family === family).map((p) => p.product_id)

/** The choice with one family's pilots set to `ids`. */
export function choose(choice: PilotChoice[], family: ChoosableFamily, ids: string[]): PilotChoice[] {
  const others = choice.filter((c) => c.family !== family.family)
  const suggested = ids.length === family.suggested.length && ids.every((id, i) => id === family.suggested[i])
  return suggested || !ids.length ? others : [...others, { family: family.family, product_ids: ids }]
}

/** Whether a pilot may be taken out: a family keeps one, unless the profile builds it without. */
export const canRemove = (family: ChoosableFamily, ids: string[]): boolean =>
  ids.length > 1 || (ids.length === 1 && !family.suggested.length)

/** The families whose name, or a product's name or key, contains the text. */
export function matching(families: ChoosableFamily[], text: string): ChoosableFamily[] {
  const q = text.trim().toLowerCase()
  if (!q) return families
  return families.filter(
    (f) =>
      f.family.toLowerCase().includes(q) ||
      f.products.some((p) => `${p.name ?? ''}\n${p.key ?? ''}`.toLowerCase().includes(q))
  )
}
