/**
 * The review priority, light, own score, supplier value and reference checks of the products on screen, read again whenever the page's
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
): { scores: Scores; failed: boolean; reload: () => void } {
  const [scores, setScores] = useState<Scores>(EMPTY)
  const [failed, setFailed] = useState(false)
  const [own, setOwn] = useState(0)
  const key = ids.join(',')
  useEffect(() => {
    let live = true
    reviewApi
      .scores(portfolioId, key ? key.split(',') : [])
      .then((s) => {
        if (!live) return
        setScores(s)
        setFailed(false)
      })
      // The columns stay empty when the review cannot be read; the table itself still works, and a page that
      // leans on the lights says so (`failed`).
      .catch(() => {
        if (!live) return
        setScores(EMPTY)
        setFailed(true)
      })
    return () => {
      live = false
    }
  }, [portfolioId, rev, own, key])
  return { scores, failed, reload: () => setOwn((n) => n + 1) }
}
