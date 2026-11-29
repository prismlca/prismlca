import { useCallback, useEffect, useRef, useState } from 'react'
import { api } from '../../lib/api'
import { errMsg } from '../../lib/errors'
import {
  aiCancel,
  aiReviseEstimate,
  aiWriteSection,
  onAiWritePhase,
  type RevisionEstimate
} from '../../lib/ai'
import { writerModel, type ReportSection } from '../../lib/report/model'
import { plainReason } from '../../lib/report/findingText'
import { NEEDS_UPDATE, storeRefusal } from '../../lib/report/revise'
import type { WriteStage } from '../../lib/report/writeStatus'
import { changedPassages, type ChangedPassage } from '../../lib/sentenceDiff'
import { ApiError } from '../../../../shared/backendError'
import type { ChapterReview, Finding } from '../../../../shared/ipc'

const CANCELED = 'Canceled — nothing was stored.'

/** The update brief, as far as this side reads it: the chapter rebased into today's positions. */
interface ReviseBrief {
  update: { text: string; request?: string; needs_update?: boolean }
  snapshot_id?: string
  text_version?: string
}

/** What a finished revision is, before the author decides about it. */
export type ReviseOutcome =
  | {
      kind: 'ready'
      /** The changed passages, as the document prints them. */
      passages: ChangedPassage[]
      review: ChapterReview | null
      /** Numbers the writer left typed out — kept for the author to decide, as after a write. */
      typed: number
      /** The proposal that stores it, as the check accepted it. */
      body: Record<string, unknown>
    }
  | { kind: 'declined'; why: string }
  | { kind: 'refused'; why: string }
  | { kind: 'unchanged' }

/**
 * "Revise…" in the chapter editor: the author's request, the estimate before it, the run, and the
 * decision after it.
 *
 * The run is the writer's ordinary conversation on the chapter's update brief, with the request in place
 * of what changed under the chapter (main/ai/writer/revise.ts): the gate and the second reader judge the
 * answer as they judge any write. Then — where a write stores at once — the check is asked once more
 * without storing, the changed passages are printed, and nothing is stored until the author says so.
 */
export default function useRevise({
  base,
  database,
  section,
  onStored
}: {
  base: string
  database: string
  section: ReportSection
  /** The chapter was stored revised: reload what depends on it. */
  onStored: () => void
}) {
  const path = `${base}/sections/${section.id}`
  const [request, setRequest] = useState('')
  const [estimate, setEstimate] = useState<RevisionEstimate | null>(null)
  const [estimateNote, setEstimateNote] = useState<string | null>('Estimating the cost…')
  const [running, setRunning] = useState(false)
  const [stage, setStage] = useState<WriteStage | null>(null)
  const [seconds, setSeconds] = useState(0)
  const [outcome, setOutcome] = useState<ReviseOutcome | null>(null)
  const [storing, setStoring] = useState(false)
  const [error, setError] = useState<string | null>(null)
  /**
   * A stopped writer that has not let go yet. Its lookups and checks do not hear the Stop, and the chapter
   * stays claimed until the call returns — a new run before that is refused ("a writer is already
   * working on this chapter"), so Revise waits for it.
   */
  const writer = useRef<Promise<unknown> | null>(null)
  const [stopping, setStopping] = useState(false)
  /** Cleared when the dialog goes: an answer that arrives later paints nothing. */
  const live = useRef(true)
  /**
   * The run in force. Stop and closing the dialog move it on, so a brief that arrives afterwards starts no
   * paid call — a Stop pressed while the brief was still being built found no writer to cancel yet — and
   * an older run's answer paints nothing.
   */
  const runs = useRef(0)
  useEffect(
    () => () => {
      live.current = false
      runs.current++
    },
    []
  )

  // The estimate, once per opening: the brief the run will be built on, priced (main/ai/writer/estimate).
  useEffect(() => {
    let current = true
    void (async () => {
      try {
        const brief = await api<ReviseBrief>('POST', `${path}/update-brief`, {})
        const priced = await aiReviseEstimate(brief, writerModel(), `${path}/proposal`)
        if (current) {
          setEstimate(priced)
          setEstimateNote(null)
        }
      } catch (e) {
        if (current) setEstimateNote(`The cost could not be estimated: ${errMsg(e)}`)
      }
    })()
    return () => {
      current = false
    }
  }, [path])

  useEffect(() => {
    if (!running) return undefined
    setSeconds(0)
    const t = window.setInterval(() => setSeconds((s) => s + 1), 1000)
    return () => window.clearInterval(t)
  }, [running])

  const run = useCallback(async () => {
    const asked = request.trim()
    if (!asked) return
    const mine = ++runs.current
    const over = (): boolean => runs.current !== mine
    setRunning(true)
    setOutcome(null)
    setError(null)
    setStage({ phase: 'brief' })
    const off = onAiWritePhase((p) => {
      if (!p.id) setStage(p)
    })
    try {
      // Fetched again rather than reused from the estimate: the brief is bound to the chapter's wording
      // and numbers of this moment, and the store refuses one that has moved.
      const brief = await api<ReviseBrief>('POST', `${path}/update-brief`, {})
      if (over()) return
      // The page's freshness answer can be older than the numbers: asked again before anything is paid.
      if (brief.update.needs_update) return setError(NEEDS_UPDATE)
      brief.update.request = asked
      const checkPath = `${path}/proposal`
      const call = aiWriteSection(brief, writerModel(), database, checkPath)
      writer.current = call
      const out = await call.finally(() => {
        if (writer.current === call) writer.current = null
        if (live.current) setStopping(false)
      })
      if (over()) return
      if (out.declined) return setOutcome({ kind: 'declined', why: out.declined })
      if (out.incomplete) return setOutcome({ kind: 'refused', why: plainReason(out.findings) })
      const body: Record<string, unknown> = {
        text: out.text,
        model: out.model,
        lookups: out.lookups,
        snapshot_id: brief.snapshot_id,
        expected_text_version: brief.text_version,
        ...(out.review ? { reviewed_by: out.review.reviewer, review: out.review } : {}),
        keep_numbers: true,
        revise: true,
        claims_unchanged: out.claimsUnchanged === true
      }
      setStage({ phase: 'checking' })
      const verdict = await api<{ storable?: boolean; findings: Finding[]; text?: string }>(
        'POST',
        checkPath,
        { ...body, store: false }
      )
      if (over()) return
      // The gate binds a typed parameter value itself; what it would store is what the author reads.
      const text = verdict.text || out.text
      if (!verdict.storable) return setOutcome({ kind: 'refused', why: plainReason(verdict.findings) })
      const changed = changedPassages(brief.update.text, text)
      if (!changed.length) return setOutcome({ kind: 'unchanged' })
      // As the document will print them: today's positions, so by position rather than through the pins.
      const halves = [...changed.map((c) => c.before), ...changed.map((c) => c.after)]
      const printed = await api<{ texts: string[] }>('POST', `${path}/resolved`, {
        texts: halves,
        pins: false
      })
        .then((r) => r.texts)
        .catch(() => halves)
      if (over()) return
      setOutcome({
        kind: 'ready',
        passages: changed.map((_c, i) => ({
          before: printed[i] ?? '',
          after: printed[changed.length + i] ?? ''
        })),
        review: out.review ?? null,
        typed: verdict.findings.filter((f) => f.kind === 'literal_number').length,
        body: { ...body, text }
      })
    } catch (e) {
      if (over()) return
      const msg = errMsg(e)
      setError(/abort|cancel/i.test(msg) ? CANCELED : msg)
    } finally {
      off()
      if (!over()) {
        setRunning(false)
        setStage(null)
      }
    }
  }, [request, path, database])

  /** Store the revision the author has read. */
  const store = useCallback(async (): Promise<boolean> => {
    if (outcome?.kind !== 'ready') return false
    setStoring(true)
    setError(null)
    try {
      const r = await api<{ stored: boolean; findings: Finding[] }>('POST', `${path}/proposal`, {
        ...outcome.body,
        store: true
      })
      if (!r.stored) {
        setOutcome({ kind: 'refused', why: plainReason(r.findings) })
        return false
      }
      onStored()
      return true
    } catch (e) {
      setError(storeRefusal(e instanceof ApiError ? e.code : undefined) ?? errMsg(e))
      return false
    } finally {
      if (live.current) setStoring(false)
    }
  }, [outcome, path, onStored])

  /** Stop a run in flight. Every report writer listens on the one key; while this dialog is open, this
   *  run is the only one ("Revise…" is not offered while another writer runs). */
  const cancel = useCallback(() => {
    runs.current++
    void aiCancel('report:ai')
    setRunning(false)
    setStage(null)
    setError(CANCELED)
    if (writer.current) setStopping(true)
  }, [])

  /** Back to the request, kept as typed, for another go. */
  const again = useCallback(() => {
    setOutcome(null)
    setError(null)
  }, [])

  return {
    request,
    setRequest,
    estimate,
    estimateNote,
    running,
    stage,
    seconds,
    outcome,
    storing,
    stopping,
    error,
    run,
    store,
    cancel,
    again
  }
}
