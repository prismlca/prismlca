/**
 * The passages two versions of a chapter differ in, sentence by sentence — what a revision is shown as
 * before it is stored: each changed passage beside the one it replaces, the untouched ones left out.
 *
 * Sentences rather than words for the pairing: the author asked for "the second paragraph shorter", and
 * what they need to see is which sentences went and what stands in their place. Inside a pair the words
 * are compared again (`wordDiff`), so a one-word change still reads as one word.
 */

/** One changed passage: the old sentences and the new ones in their place. Either side may be empty. */
export interface ChangedPassage {
  before: string
  after: string
}

/** A text as its sentences and paragraph breaks. A placeholder never holds a space, so `{{a.0.b}}` and
 *  a decimal point stay inside their sentence; an abbreviation that splits one in two only makes a
 *  passage finer, never wrong. */
export function sentences(text: string): string[] {
  return text
    .split(/(?<=[.!?:;])\s+|\n+/)
    .map((s) => s.trim())
    .filter(Boolean)
}

export function changedPassages(before: string, after: string): ChangedPassage[] {
  const a = sentences(before)
  const b = sentences(after)
  // Longest common subsequence over sentences: a chapter has dozens, never thousands.
  const lcs: number[][] = Array.from({ length: a.length + 1 }, () => new Array(b.length + 1).fill(0))
  for (let i = a.length - 1; i >= 0; i--)
    for (let j = b.length - 1; j >= 0; j--)
      lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1])

  const out: ChangedPassage[] = []
  let removed: string[] = []
  let added: string[] = []
  const flush = (): void => {
    if (removed.length || added.length) out.push({ before: removed.join(' '), after: added.join(' ') })
    removed = []
    added = []
  }
  let i = 0
  let j = 0
  while (i < a.length || j < b.length) {
    if (i < a.length && j < b.length && a[i] === b[j]) {
      flush()
      i++
      j++
    } else if (j >= b.length || (i < a.length && lcs[i + 1][j] >= lcs[i][j + 1])) {
      removed.push(a[i++])
    } else {
      added.push(b[j++])
    }
  }
  flush()
  return out
}
