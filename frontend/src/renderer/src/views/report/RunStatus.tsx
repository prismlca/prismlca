/**
 * The report rail's pulse and status line: what the panel is doing right now — a "Write all" run, a
 * translation of the study texts, one chapter being written, the staleness check — and, when nothing
 * runs, what is left to do. It stands in the foot, the one part of the rail visible whichever group is
 * open; the buttons beside it (approve, write, cancel) stay with the panel that owns their actions.
 */
import { BusyClock } from '../../components/Busy'
import { chapterLabel, type ReportSection } from '../../lib/report/model'
import { stateCounts, stateSummary } from '../../lib/report/chapterStatus'
import { CHECK_LABEL, checkProgressText, type CheckProgress } from '../../lib/report/staleness'
import { stageBrief, writeStatus, type WriteStage } from '../../lib/report/writeStatus'
import type useChapterWriter from './useChapterWriter'

type Writer = ReturnType<typeof useChapterWriter>

/** A bar that fills with `done` of `total` and shimmers while it waits for the next step. */
function Pulse({ done, total, label }: { done: number; total: number; label?: string }): React.JSX.Element {
  return (
    <div
      className="rsec-progress working"
      role="progressbar"
      aria-label={label}
      aria-valuemin={0}
      aria-valuemax={total}
      aria-valuenow={done}
    >
      <span
        style={{ width: `${Math.max(4, Math.round((Math.min(done, total) / Math.max(1, total)) * 100))}%` }}
      />
    </div>
  )
}

export default function RunStatus({
  writingAll,
  lanes,
  translating,
  writingOne,
  stage,
  writeSeconds,
  checking,
  checkProgress,
  counts,
  unchecked,
  foot
}: {
  writingAll: Writer['writingAll']
  lanes: Writer['lanes']
  /** A translation of the study texts started on its own (not inside a run): its note and its count. */
  translating: { note: string | null; progress: { done: number; total: number } | null } | null
  writingOne: ReportSection | undefined
  stage: WriteStage | null
  writeSeconds: number
  checking: boolean
  checkProgress: CheckProgress | null
  counts: ReturnType<typeof stateCounts>
  /** The last check did not come through, so the summary is not a clean bill of health (V200). */
  unchecked: boolean
  /** What the language plan has to say about the run ahead (V201). */
  foot: string | null
}): React.JSX.Element {
  return (
    <>
      {/* The run's pulse, above the buttons it belongs to: a bar that fills per finished chapter
          and shimmers while one is being written — the counter alone read as a hang between two
          completions, which on a reasoning model is minutes apart. */}
      {writingAll ? (
        <Pulse done={writingAll.done} total={writingAll.total} />
      ) : translating ? (
        // The translation's batches, counted as they land — the same bar, because it is the same kind of
        // wait. Before its first count the bar only shimmers.
        <Pulse
          done={translating.progress?.done ?? 0}
          total={translating.progress?.total ?? 1}
          label="Translating study texts"
        />
      ) : checking && checkProgress && checkProgress.total > 0 ? (
        // The check's study, counted solve by solve — the same bar as the run above, because it is
        // the same kind of wait: long, and with a count the backend can give.
        <Pulse done={checkProgress.done} total={checkProgress.total} label={CHECK_LABEL} />
      ) : null}
      <span className="p">
        {writingAll
          ? // The run's own words, not the stored-state summary: "Every chapter written" under a
            // running bar read as if the run were already over. Count plus
            // the chapters still open, so the wait has names.
            `Writing ${writingAll.done} of ${writingAll.total}` +
            (() => {
              const open = writingAll.steps.filter((s) => !writingAll.finished.includes(s.id))
              if (!open.length) return ' — finishing up…'
              // With what each is doing, where a lane has said. A chapter deep in its lookups shows
              // its counter, which is the only number that says how much of the wait is left; one
              // that has not started yet shows its name alone, which is also the truth (V269).
              const shown = open.slice(0, 3).map((s) => {
                const what = stageBrief(lanes[s.id] ?? null)
                return what ? `${s.title} (${what})` : s.title
              })
              return ` · still open: ${shown.join(', ')}${open.length > 3 ? ` +${open.length - 3} more` : ''}`
            })()
          : translating
            ? translating.note || 'Translating study texts…'
            : writingOne && stage
              ? // One chapter on its own: the same idea as the run's line, for the case that had none.
                // `stage` is the gate, not `writing` alone — storing a refused draft also holds that
                // marker, and it is neither a model call nor minutes long.
                writeStatus(chapterLabel(writingOne), stage, writeSeconds)
              : (() => {
                  const parts = [
                    // What is left to do, in the order the author does it: write, update, answer, check,
                    // read and approve. Everything a model settled on its own stays out of this line.
                    stateSummary(counts),
                    // The check that did not come through (V200): without it the line above would read as
                    // a clean bill of health. Not while a fresh check is running: the next item says that.
                    unchecked && !checking ? 'out of date: not checked' : '',
                    // A language the panel could not read is a fact about the run *ahead* (V201).
                    foot ?? ''
                  ]
                    .filter(Boolean)
                    .join(' · ')
                  // The check runs for minutes on a cold cache, and a still "checking…" read as a hang.
                  // The count from the backend says whether it moves and how long is left; the clock
                  // stands in until the build has reported. The check leads the line: it is what the bar
                  // right above it measures, and behind the summary it read as one more item of it.
                  return (
                    <>
                      {checking ? (
                        <>
                          {checkProgress && checkProgress.total > 0 ? (
                            <span role="status" aria-live="polite">
                              {checkProgressText(checkProgress)}
                            </span>
                          ) : (
                            <BusyClock label={CHECK_LABEL} />
                          )}
                          {parts ? ' · ' : ''}
                        </>
                      ) : null}
                      {parts}
                    </>
                  )
                })()}
      </span>
    </>
  )
}
