/**
 * How many substances a weighed recipe hands on, and which trade forms stay whole to keep within that.
 *
 * A trade form ("SLES 27 % solution") is booked as its constituents when its datasheet adds up to 100 %, so one
 * recipe line can become three or four substances. The research log keeps one finding per substance, beside up
 * to sixty part entries, and every reader of the log (health check, review dossier) is sized for that sum: a
 * recipe that fell apart into ninety substances would push counted masses out of the log. Above the cap, the
 * trade forms with the smallest shares are booked as dosed — the same mass under the trade form's name — so the
 * coarser booking falls on the least mass.
 */

/** Substances one recipe hands on at most. Above the lines handed on, so a recipe that splits nothing never meets it. */
export const RECIPE_SUBSTANCE_CAP = 40

/** One substance once, as the research log merges them (`bomLogEntry.recipeFindings`): case and spaces aside. */
const substanceKey = (name: string): string => name.trim().toLowerCase()

export interface SplitCandidate<T> {
  line: T
  /** Share of the mixture. */
  share: number
  /** The name the line is booked under when it is not split. */
  whole: string
  /** The constituents' names when the line may be split; absent when it is booked as dosed anyway. */
  parts?: string[]
}

/**
 * The lines to book as dosed although their datasheet would split them: none while the recipe stays within
 * `cap` substances, else the splittable lines with the smallest shares — each only when keeping it whole lowers
 * the count (a trade form of water and a surfactant the recipe doses elsewhere too adds its own name and removes
 * nothing). Should that not reach the cap, smallest first regardless: with every line whole the count is at most
 * the number of lines.
 */
export function tradeFormsKeptWhole<T>(
  lines: ReadonlyArray<SplitCandidate<T>>,
  cap = RECIPE_SUBSTANCE_CAP
): Set<T> {
  const whole = new Set<T>()
  const count = (): number =>
    new Set(lines.flatMap((l) => (l.parts && !whole.has(l.line) ? l.parts : [l.whole]).map(substanceKey)))
      .size
  let n = count()
  if (n <= cap) return whole
  const bySize = lines.filter((l) => l.parts).sort((a, b) => a.share - b.share)
  for (const l of bySize) {
    whole.add(l.line)
    const next = count()
    if (next < n) n = next
    else whole.delete(l.line)
    if (n <= cap) return whole
  }
  for (const l of bySize) {
    if (n <= cap) break
    whole.add(l.line)
    n = count()
  }
  return whole
}
