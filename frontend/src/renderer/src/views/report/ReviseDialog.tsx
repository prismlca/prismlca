import Overlay from '../../components/Overlay'
import Busy from '../../components/Busy'
import { chapterLabel, type ReportSection } from '../../lib/report/model'
import { costLine, readingLine } from '../../lib/report/revise'
import { writeStatus } from '../../lib/report/writeStatus'
import { wordDiff } from '../../lib/wordDiff'
import type { ChangedPassage } from '../../lib/sentenceDiff'
import useRevise from './useRevise'

/** One changed passage: the old sentences with what goes struck through, the new ones with what comes in
 *  underlined. An empty side says so rather than showing a blank line. */
function Passage({ passage }: { passage: ChangedPassage }): JSX.Element {
  const parts = wordDiff(passage.before, passage.after)
  return (
    <div className="rsec-revise-pair">
      <p className="hint rsec-patch-label">
        <b>Before</b>
      </p>
      <p className="rsec-worddiff">
        {passage.before ? (
          parts.map((p, i) =>
            p.kind === 'same' ? (
              <span key={i}>{p.text}</span>
            ) : p.kind === 'removed' ? (
              <del key={i}>{p.text}</del>
            ) : null
          )
        ) : (
          <span className="hint">(new)</span>
        )}
      </p>
      <p className="hint rsec-patch-label">
        <b>After</b>
      </p>
      <p className="rsec-worddiff">
        {passage.after ? (
          parts.map((p, i) =>
            p.kind === 'same' ? (
              <span key={i}>{p.text}</span>
            ) : p.kind === 'added' ? (
              <ins key={i}>{p.text}</ins>
            ) : null
          )
        ) : (
          <span className="hint">(taken out)</span>
        )}
      </p>
    </div>
  )
}

/**
 * "Revise…": the author asks the writer for a targeted change to one chapter, in their own words. The
 * request, the cost before the run, the run's progress, and then the changed sentences against the old
 * ones — stored only when the author says so. Opened from the chapter editor, over it.
 */
export default function ReviseDialog({
  base,
  database,
  section,
  onStored,
  onClose
}: {
  base: string
  database: string
  section: ReportSection
  /** Stored: the panel reloads the report and its freshness. */
  onStored: () => void
  onClose: () => void
}): JSX.Element {
  const r = useRevise({ base, database, section, onStored })
  const label = chapterLabel(section)
  const title = `Revise “${label}”`
  // Closing while the writer runs stops it: nothing it would bring back could be stored any more.
  const close = (): void => {
    if (r.running) r.cancel()
    onClose()
  }
  const outcome = r.outcome
  return (
    <Overlay onClose={close} className="modal sheet rsec-patch rsec-revise" label={title}>
      <div className="sheet-head">
        <div className="sheet-head-grow">
          <h3>{title}</h3>
        </div>
        <button className="sheet-x" aria-label="Close" onClick={close}>
          ✕
        </button>
      </div>
      <div className="rsec-patch-body">
        {!outcome ? (
          <>
            <p className="hint rsec-patch-lead">
              Say what should change — “shorten the second paragraph”, “say this more carefully”, “link the
              numbers I typed”. The writer changes only that, the check and the second reader read the result
              like any chapter, and nothing is stored until you have seen the changed sentences.
            </p>
            {section.extra_instructions?.trim() ? (
              <p className="hint">
                This chapter’s additional instructions still apply: “{section.extra_instructions.trim()}”
              </p>
            ) : null}
            <textarea
              aria-label="What should change"
              rows={4}
              value={r.request}
              disabled={r.running}
              autoFocus
              placeholder="What should change in this chapter?"
              onChange={(e) => r.setRequest(e.target.value)}
            />
            <p className="hint rsec-revise-cost">{r.estimate ? costLine(r.estimate) : r.estimateNote}</p>
            {r.running ? <p className="meta">{writeStatus(label, r.stage, r.seconds, 'Revising')}</p> : null}
          </>
        ) : outcome.kind === 'ready' ? (
          <>
            <p className="hint rsec-patch-lead">
              What the revision changes, as the document will print it: <del>struck through</del> goes,{' '}
              <ins>underlined</ins> comes in, and every other sentence stays as it is. Nothing is stored yet.
            </p>
            {outcome.passages.map((passage, i) => (
              <Passage key={i} passage={passage} />
            ))}
            <p className="hint">{readingLine(outcome.review)}</p>
            {outcome.typed ? (
              <p className="hint">
                {outcome.typed === 1 ? 'A number is' : `${outcome.typed} numbers are`} still typed out rather
                than linked — kept with the chapter for you to decide.
              </p>
            ) : null}
          </>
        ) : (
          <p className="rsec-findings">
            {outcome.kind === 'declined'
              ? `The writer did not make this change: ${outcome.why}`
              : outcome.kind === 'refused'
                ? `The revision could not be stored: ${outcome.why}`
                : 'The revision came back without a change to the chapter.'}{' '}
            Nothing was stored.
          </p>
        )}
        {r.error ? <p className="chat-error">{r.error}</p> : null}
      </div>
      <div className="sheet-foot">
        <div className="acts">
          {r.running ? (
            <button className="btn" onClick={r.cancel}>
              Stop
            </button>
          ) : outcome ? (
            <>
              <button className="btn" disabled={r.storing} onClick={r.again}>
                Change the request
              </button>
              {outcome.kind === 'ready' ? (
                <>
                  <button className="btn" disabled={r.storing} onClick={close}>
                    Discard
                  </button>
                  <button
                    className="btn primary"
                    disabled={r.storing}
                    title="Store the revised chapter. Its earlier wording stays under “Earlier wording”."
                    onClick={() => void r.store().then((stored) => stored && onClose())}
                  >
                    {r.storing ? <Busy label="Storing" /> : 'Store revision'}
                  </button>
                </>
              ) : (
                <button className="btn" onClick={close}>
                  Close
                </button>
              )}
            </>
          ) : (
            <button
              className="btn primary"
              disabled={!r.request.trim() || r.stopping}
              title={r.stopping ? 'The stopped writer is still letting go of the chapter' : undefined}
              onClick={() => void r.run()}
            >
              {r.stopping ? <Busy label="Stopping" /> : 'Revise'}
            </button>
          )}
        </div>
      </div>
    </Overlay>
  )
}
