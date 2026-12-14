/**
 * A batch worker's assignment in its chat (shared/workerBrief.ts): closed to its first line, since it runs to
 * several screens, and opened to its sections under headings with their line breaks kept — not the tagged text
 * the worker reads.
 */
import type { WorkerBrief as Brief } from '../../../shared/workerBrief'

export function WorkerBrief({ brief }: { brief: Brief }): JSX.Element {
  return (
    <details className="chat-brief">
      <summary>The worker&apos;s assignment</summary>
      {brief.intro ? <p className="chat-brief-text">{brief.intro}</p> : null}
      {brief.sections.map((s, i) => (
        <section key={i} className="chat-brief-section" aria-label={s.title || undefined}>
          {s.title ? (
            <h6>
              {s.title}
              {s.note ? <span className="chat-brief-note"> · {s.note}</span> : null}
            </h6>
          ) : null}
          <p className="chat-brief-text">{s.body}</p>
        </section>
      ))}
    </details>
  )
}
