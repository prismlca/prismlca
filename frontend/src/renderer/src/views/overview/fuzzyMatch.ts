/** Word-wise fuzzy match: every query token must appear in the name as a substring or,
 * failing that, as a character subsequence ("ptbtl" still finds "pet-bottle-2025"). */
export function fuzzyMatch(name: string, query: string): boolean {
  const hay = name.toLowerCase()
  return query
    .toLowerCase()
    .split(/\s+/)
    .filter(Boolean)
    .every((token) => {
      if (hay.includes(token)) return true
      let i = 0
      for (const ch of hay) if (ch === token[i]) i++
      return i >= token.length
    })
}
