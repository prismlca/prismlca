/**
 * The review priority, light, own score and canary of the products on screen, read again whenever the page's
 * products change (`rev`) or another page is shown. The product table shows them as columns, the product
 * panel with their reasons. Only the ids asked for travel: the scoring sees the whole portfolio either way.
 */
import { useEffect, useState } from 'react'

import { reviewApi, type Scores } from './reviewApi'

const EMPTY: Scores = { scores: {}, methods: [] }

export function useScores(
  portfolioId: string,
  rev: number,
  ids: string[]
): { scores: Scores; reload: () => void } {
  const [scores, setScores] = useState<Scores>(EMPTY)
  const [own, setOwn] = useState(0)
  const key = ids.join(',')
  useEffect(() => {
    let live = true
    reviewApi
      .scores(portfolioId, key ? key.split(',') : [])
      .then((s) => live && setScores(s))
      // The columns stay empty when the review cannot be read; the table itself still works.
      .catch(() => live && setScores(EMPTY))
    return () => {
      live = false
    }
  }, [portfolioId, rev, own, key])
  return { scores, reload: () => setOwn((n) => n + 1) }
}
