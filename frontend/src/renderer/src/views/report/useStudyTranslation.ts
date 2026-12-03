/**
 * Carrying the study's own texts — and the indicator names — into the report language: the translate
 * button's call, and the first step of a "Write all" whose study is in another language. Its note and
 * its count feed the button's hint and the rail's foot; Cancel there pulls it like every report call.
 */
import { useCallback, useState, type Dispatch, type MutableRefObject, type SetStateAction } from 'react'
import { api } from '../../lib/api'
import { aiTranslateStudyTexts, onAiTranslateProgress } from '../../lib/ai'
import { writerModel } from '../../lib/report/model'

export default function useStudyTranslation({
  base,
  load,
  onChanged,
  showAiError,
  setError,
  setWriting,
  cancelled
}: {
  base: string
  load: () => Promise<void>
  onChanged?: () => void
  showAiError: (e: unknown) => void
  setError: (message: string | null) => void
  /** The writer's busy marker: a translation holds it as 'translations', so no other model call starts. */
  setWriting: Dispatch<SetStateAction<string | null>>
  /** Set by the foot's Cancel. */
  cancelled: MutableRefObject<boolean>
}): {
  translateNote: string | null
  translateProgress: { done: number; total: number } | null
  translateStudy: (costRun?: string, scope?: 'all' | 'foreign') => Promise<void>
} {
  //: What the translate button last said — collection progress, then the counts.
  const [translateNote, setTranslateNote] = useState<string | null>(null)
  //: How far a translation has come, text by text — the foot's bar while one runs, null otherwise.
  const [translateProgress, setTranslateProgress] = useState<{ done: number; total: number } | null>(null)

  /**
   * Carry the study's own prose into the report language (V123, released with "automatische
   * Übersetzung durch AI"). Collecting is the backend's deterministic walk; the model only
   * translates that fixed list, and the backend drops any key that was never a candidate — the
   * same division of labour as the abbreviations. Texts already in the report language are stored
   * as checked, so the next run has nothing open instead of re-asking forever.
   */
  const translateStudy = useCallback(
    async (costRun?: string, scope: 'all' | 'foreign' = 'all') => {
      setWriting('translations')
      setError(null)
      //: Past this point the translations are on their way to the store.
      let saving = false
      // The foot's Cancel pulls 'report:ai'; a translation started on its own has to start uncancelled.
      // Inside "Write all" the run has just reset it anyway.
      cancelled.current = false
      setTranslateNote('Collecting study texts (computes the report data if not cached)…')
      try {
        const found = await api<{
          open: Array<{ key: string; text: string }>
          unchanged: Array<{ key: string; text: string }>
          total: number
          stored: number
          language: string
          /** Open review findings in another language than the report's (V425). */
          foreign?: Array<{ key: string; text: string }>
        }>('POST', `${base}/translations`, {})
        // The unchanged ones ride along on purpose: a stored answer that IS the source is either
        // genuinely in the report language or a lazy model keeping a short scenario name — asking
        // again is cheap, and it is the only way a stuck German label ever gets unstuck.
        // With the study already in the report language only the reviewer's English goes (V425): the
        // rest would come back as it went, paid for.
        const candidates =
          scope === 'foreign' ? (found.foreign ?? []) : [...found.open, ...(found.unchanged ?? [])]
        if (!candidates.length) {
          setTranslateNote(
            found.total ? 'Every study text is already covered.' : 'No study texts to translate.'
          )
          return
        }
        // Cancelled while the texts were being collected: no model call has started for Cancel to pull.
        if (cancelled.current) {
          setTranslateNote('Translation cancelled — nothing was stored.')
          return
        }
        setTranslateNote(`Translating ${candidates.length} study texts…`)
        setTranslateProgress({ done: 0, total: candidates.length })
        // This line used to stand unchanged for nine and a half minutes — half of a whole run, with
        // nothing to say whether anything was happening (V171). The main process cuts the translation
        // into batches now, and every batch that lands moves the count.
        const offProgress = onAiTranslateProgress((p) => {
          setTranslateNote(`Translating study texts — ${p.done} of ${p.total}…`)
          setTranslateProgress({ done: p.done, total: p.total })
        })
        const { resolved } = await aiTranslateStudyTexts(
          candidates,
          found.language,
          writerModel(),
          costRun
        ).finally(offProgress)
        // A Cancel does not throw here: the batches that were done come back and the rest is dropped. What
        // came back is paid for and checked key by key on the way in, so it is kept — and the note says so.
        const stopped = cancelled.current
        if (stopped && !Object.keys(resolved).length) {
          setTranslateNote('Translation cancelled — nothing was stored.')
          return
        }
        saving = true
        const stored = await api<{
          translated: number
          identical: number
          dropped: string[]
          /** Candidates whose translation changed a figure — refused, with the reason. */
          rejected?: Array<{ key: string; text: string; reason: string }>
        }>('POST', `${base}/translations/set`, { resolved })
        const rejected = stored.rejected ?? []
        setTranslateNote(
          (stopped ? 'Translation cancelled — kept what was done: ' : '') +
            `${stored.translated} translated, ${stored.identical} already in the report language` +
            (stored.dropped.length ? `, ${stored.dropped.length} dropped` : '') +
            // Said with the first reason: a translation that changes a number is refused, because a stored
            // translation is a source the check quotes figures from.
            (rejected.length
              ? `, ${rejected.length} refused — ${rejected[0].reason} (“${rejected[0].text.slice(0, 60)}”)`
              : '') +
            '.'
        )
        await load()
        onChanged?.()
      } catch (e) {
        // A cancel that aborts the model call may arrive here as an error; it is the author's own doing and
        // says so instead of an error banner — nothing was sent to be stored yet. A failure while storing is
        // an error whatever was clicked before it: the outcome of that write is not known here.
        if (cancelled.current && !saving) setTranslateNote('Translation cancelled — nothing was stored.')
        else {
          setTranslateNote(null)
          showAiError(e)
        }
      } finally {
        setTranslateProgress(null)
        setWriting(null)
      }
    },
    [base, load, onChanged, showAiError, setError, setWriting, cancelled]
  )
  return { translateNote, translateProgress, translateStudy }
}
