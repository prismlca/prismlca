import {
  useCallback,
  useEffect,
  useState,
  type Dispatch,
  type MutableRefObject,
  type SetStateAction
} from 'react'
import { api } from '../../lib/api'
import { errMsg } from '../../lib/errors'
import { loadDrafts, saveDrafts, type Draft, type Finding } from '../../lib/report/draftCache'
import { draftRefusal } from '../../lib/report/draftRefusal'
import { DRAFT_OUTDATED } from '../../lib/report/findingText'
import { chapterLabel, type StoredReportFull } from '../../lib/report/model'

/**
 * The chapters the gate refused, held OUTSIDE the report, and the one way such a text enters it.
 *
 * The text was paid for and the author must see it, but it must be neither storable by an accidental
 * blur (the plain section endpoint knows no gate) nor silently thrown away by the next reload. It only
 * enters the report through the gate ("Check & store") — and only while the report is still the one
 * it was written against: a draft carries the snapshot and the chapter wording of its brief, and the
 * backend refuses it once either has moved. The draft stays held then, with a sentence saying why.
 */
export default function useHeldDrafts({
  base,
  baseRef,
  reportRef,
  setWriting,
  setNote,
  setError,
  load,
  loadStaleness,
  onChanged
}: {
  base: string
  /** The report the panel serves NOW — see `useChapterWriter`. */
  baseRef: MutableRefObject<string>
  reportRef: MutableRefObject<StoredReportFull | null>
  setWriting: (sectionId: string | null) => void
  setNote: (note: string | null) => void
  setError: (e: string | null) => void
  load: () => Promise<void>
  loadStaleness: () => Promise<unknown>
  onChanged?: () => void
}): {
  drafts: Record<string, Draft>
  setDrafts: Dispatch<SetStateAction<Record<string, Draft>>>
  findings: Record<string, Finding[]>
  setFindings: Dispatch<SetStateAction<Record<string, Finding[]>>>
  reloadDrafts: () => void
  storeDraft: (sectionId: string) => Promise<void>
  discardDraft: (sectionId: string) => void
  setDraftText: (sectionId: string, text: string) => void
} {
  //: Both seeded from the per-viewer draft cache (V424a): a refused chapter's text and the gate's reasons
  //: for it survive a reload. Lazily, so the save effect below never writes an empty set over the cache
  //: on mount.
  const [findings, setFindings] = useState<Record<string, Finding[]>>(() => loadDrafts(base).findings)
  const [drafts, setDrafts] = useState<Record<string, Draft>>(() => loadDrafts(base).drafts)
  // Mirrored to the cache on every change. `baseRef`, not `base`: on a report switch this effect does not
  // run (neither map changed in that render), and `reloadDrafts` then loads the new report's own set —
  // so one report's drafts can never be written under another's key.
  useEffect(() => {
    saveDrafts(baseRef.current, drafts, findings)
  }, [drafts, findings, baseRef])

  /** The drafts and reasons of the report now open, from the cache. Stable: the panel's switch effect
   *  lists the reset that calls it. */
  const reloadDrafts = useCallback((): void => {
    const cached = loadDrafts(baseRef.current)
    setFindings(cached.findings)
    setDrafts(cached.drafts)
  }, [baseRef])

  const storeDraft = useCallback(
    async (sectionId: string) => {
      const draft = drafts[sectionId]
      if (!draft) return
      setWriting(sectionId)
      try {
        const verdict = await api<{ ok: boolean; stored: boolean; findings: Finding[] }>(
          'POST',
          `${base}/sections/${sectionId}/proposal`,
          {
            // The snapshot and the wording the draft was written against travel in it: the backend
            // refuses a draft whose numbers or chapter have moved since, instead of overwriting.
            ...draft,
            store: true,
            // A draft a second model read keeps that reading: the gate then decides on the contract.
            ...(draft.review ? { reviewed_by: draft.review.reviewer } : {}),
            // Stored on purpose: typed numbers left in it become open points, not a refusal.
            keep_numbers: true
          }
        )
        setFindings((f) => ({ ...f, [sectionId]: verdict.findings }))
        if (verdict.stored) {
          setDrafts((d) => {
            const next = { ...d }
            delete next[sectionId]
            return next
          })
          setNote('Draft passed the figures-and-placeholders check and was stored — expert review pending.')
          await load()
          await loadStaleness()
          onChanged?.()
        }
      } catch (e) {
        // Refused because the report moved under the draft: the draft stays, and the author is told
        // what happened in terms of the draft rather than of the request — under the draft, where the
        // button was pressed, and for as long as the draft is held.
        const section = reportRef.current?.sections.find((s) => s.id === sectionId)
        const moved = draftRefusal(
          (e as { code?: string } | null)?.code,
          section ? chapterLabel(section) : 'this chapter'
        )
        if (moved) {
          setFindings((f) => ({ ...f, [sectionId]: [{ kind: DRAFT_OUTDATED, detail: moved }] }))
          // The chapter list may be what is behind: show the wording that is stored now.
          await load()
        } else setError(errMsg(e))
      } finally {
        setWriting(null)
      }
    },
    [drafts, base, load, loadStaleness, onChanged, setNote, setError, setWriting, reportRef]
  )

  const discardDraft = useCallback((sectionId: string): void => {
    setDrafts((d) => {
      const next = { ...d }
      delete next[sectionId]
      return next
    })
    setFindings((f) => ({ ...f, [sectionId]: [] }))
  }, [])

  /** An edited draft is not the text the second reader read: its reading goes, and storing it is judged
   *  by the gate alone. What it was written against stays — it is still that draft. */
  const setDraftText = useCallback(
    (sectionId: string, text: string): void =>
      setDrafts((d) => ({ ...d, [sectionId]: { ...d[sectionId], text, review: null } })),
    []
  )

  return { drafts, setDrafts, findings, setFindings, reloadDrafts, storeDraft, discardDraft, setDraftText }
}
