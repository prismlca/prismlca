/**
 * Report text changed from outside the page — an external agent's `report_edit` — and the page's two
 * duties towards it.
 *
 * It says which chapter the author has open for editing, so the app refuses an outside write to that
 * chapter instead of letting it land under the text box. And it takes a change to any other chapter
 * of the shown report as soon as it is stored, keeping what the author is typing: the open chapter's
 * text and the version it was opened on stay as the box has them, everything else is the stored state,
 * and the staleness check runs again, because the changed chapter now waits for a release.
 */
import { useEffect, useRef, type Dispatch, type MutableRefObject, type SetStateAction } from 'react'
import { api } from '../../lib/api'
import { onMcpEvent } from '../../lib/mcp'
import type { StoredReportFull } from '../../lib/report/model'

/** `fresh` with the chapter being typed in left as the page has it. */
export function keepTyped(
  fresh: StoredReportFull,
  shown: StoredReportFull | null,
  openId: string | null
): StoredReportFull {
  const typed = openId ? shown?.sections.find((s) => s.id === openId) : undefined
  if (!typed) return fresh
  return {
    ...fresh,
    sections: fresh.sections.map((s) =>
      s.id === typed.id ? { ...s, text: typed.text, text_version: typed.text_version } : s
    )
  }
}

export function useOutsideEdits(o: {
  database: string
  reportId: string
  /** The report's API base (`reportBase`) — a chapter's claim is keyed under it. */
  base: string
  /** The chapter open in the editor, if any. */
  openId: string | null
  reportRef: MutableRefObject<StoredReportFull | null>
  setReport: Dispatch<SetStateAction<StoredReportFull | null>>
  /** The page's staleness check: a chapter changed from outside waits for a release, and that is its to say. */
  loadStaleness: () => Promise<unknown>
}): void {
  const { database, reportId, base, openId, reportRef, setReport, loadStaleness } = o

  useEffect(() => {
    if (!openId) return
    window.prism.ai.editingChapter(`${base}/sections/${openId}`)
    return () => window.prism.ai.editingChapter(null)
  }, [base, openId])

  const now = useRef({ base, openId })
  now.current = { base, openId }
  useEffect(
    () =>
      onMcpEvent((ev) => {
        if (ev.type !== 'refresh' || ev.database !== database || ev.report !== reportId) return
        void api<StoredReportFull>('GET', base)
          .then((fresh) => {
            // A report the page has left in the meantime is not this one's to replace.
            if (now.current.base !== base) return
            setReport((shown) => {
              const next = keepTyped(fresh, shown, now.current.openId)
              reportRef.current = next
              return next
            })
            void loadStaleness()
          })
          // The page's own next load reports a backend that is gone; this one is only a courtesy.
          .catch(() => {})
      }),
    [database, reportId, base, reportRef, setReport, loadStaleness]
  )
}
