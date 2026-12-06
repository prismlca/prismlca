/**
 * Each product's review priority, light, own score and canary, read again whenever the page's products
 * change (`rev`). The product table shows them as columns, the product panel with their reasons.
 */
import { useEffect, useState } from 'react'

import { reviewApi, type Scores } from './reviewApi'

const EMPTY: Scores = { scores: {}, methods: [] }

export function useScores(portfolioId: string, rev: number): { scores: Scores; reload: () => void } {
  const [scores, setScores] = useState<Scores>(EMPTY)
  const [own, setOwn] = useState(0)
  useEffect(() => {
    let live = true
    reviewApi
      .scores(portfolioId)
      .then((s) => live && setScores(s))
      // The columns stay empty when the review cannot be read; the table itself still works.
      .catch(() => live && setScores(EMPTY))
    return () => {
      live = false
    }
  }, [portfolioId, rev, own])
  return { scores, reload: () => setOwn((n) => n + 1) }
}
