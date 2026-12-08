/**
 * The review queue's groups past their first page: which page each shows, and its items there. A read of the whole
 * queue after a person's action starts every group at its first page again; a read while a run moves on keeps the
 * page a person is looking at and reads it again (the first page again where the group has shrunk below it).
 */
import { useCallback, useRef, useState } from 'react'

import { reviewApi, type QueueGroup, type ReviewItem, type ReviewQueue } from './reviewApi'

type Pages = Partial<Record<QueueGroup, { offset: number; items: ReviewItem[] }>>

export function useQueuePages(
  portfolioId: string,
  fail: (e: unknown) => void
): {
  pages: Pages
  page: (group: QueueGroup, offset: number) => void
  clear: () => void
  reread: (next: ReviewQueue) => void
} {
  const [pages, setPages] = useState<Pages>({})
  const shown = useRef<Pages>({})
  shown.current = pages
  const failed = useRef(fail)
  failed.current = fail

  const page = useCallback(
    (group: QueueGroup, offset: number): void => {
      void reviewApi
        .queue(portfolioId, { group, offset })
        .then((res) => setPages((cur) => ({ ...cur, [group]: { offset, items: res.groups[group] } })))
        .catch((e: unknown) => failed.current(e))
    },
    [portfolioId]
  )
  const clear = useCallback((): void => setPages({}), [])
  const reread = useCallback(
    (next: ReviewQueue): void => {
      for (const [group, at] of Object.entries(shown.current) as Array<[QueueGroup, { offset: number }]>) {
        if (at.offset < next.counts[group]) page(group, at.offset)
        else
          setPages((cur) => {
            const rest = { ...cur }
            delete rest[group]
            return rest
          })
      }
    },
    [page]
  )
  return { pages, page, clear, reread }
}
