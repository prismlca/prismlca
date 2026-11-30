/**
 * Tells the Report page how many written chapters wait for the author's approval, and how many of
 * those the model has moved under — the two numbers its export gate asks with (`reviewRefusal`). The
 * chapter list holds the staleness verdicts they are counted from; the export buttons live one level up.
 */
import { useEffect } from 'react'
import { reviewPendingCount, updatePendingCount } from '../../lib/report/staleness'

export function useApprovalPending(
  sections: { id: string; text?: string | null }[],
  stale: Record<string, { review?: string | null; remedy?: string | null }>,
  tell: ((pending: number, toUpdate: number) => void) | undefined
): void {
  const pending = reviewPendingCount(sections, stale)
  const toUpdate = updatePendingCount(sections, stale)
  useEffect(() => {
    tell?.(pending, toUpdate)
  }, [pending, toUpdate, tell])
}
