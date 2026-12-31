/**
 * The families the run released itself, for you to look at afterwards: those whose pilots have a blocking finding
 * of their AI review open come first, with the finding, since every follower started from that pilot. Nothing here
 * holds the run back. A long list shows its first families and the rest on a click.
 */
import { useState } from 'react'

import type { PilotSummary } from '../../../../shared/orchestration'
import ClampText from './ClampText'

type Family = PilotSummary['families'][number]

/** Families shown before "Show all". */
const FIRST = 20

const blockingOf = (f: Family): number => f.pilots.reduce((n, t) => n + (t.blocking?.length ?? 0), 0)

export default function AutoReleased({
  families,
  onOpen
}: {
  families: Family[]
  onOpen: (database: string, chatId: string) => void
}): JSX.Element | null {
  const [all, setAll] = useState(false)
  const released = families
    .filter((f) => f.released_by === 'auto')
    .sort((a, b) => Number(blockingOf(b) > 0) - Number(blockingOf(a) > 0))
  if (!released.length) return null
  const blocking = released.filter(blockingOf).length
  const shown = all ? released : released.slice(0, FIRST)
  return (
    <section className="orch-card" role="region" aria-label="Released automatically">
      <div className="orch-card-head">
        <h4>Released automatically</h4>
        <span className="orch-card-count">
          {released.length} famil{released.length === 1 ? 'y' : 'ies'}
          {blocking ? ` · ${blocking} with a blocking finding in a pilot` : ''}
        </span>
      </div>
      <p className="orch-card-hint">
        The run let these families go on once their pilots were built and checked, without waiting for you.
        What a pilot got wrong its followers may have taken over: start with the families that have a blocking
        finding.
      </p>
      <div className="orch-card-table">
        <table className="orch-table" aria-label="Families released automatically">
          <thead>
            <tr>
              <th>Family</th>
              <th>Pilots</th>
              <th className="orch-num" title="What the workers gave their own models, of 100">
                Own score
              </th>
              <th>Blocking findings</th>
            </tr>
          </thead>
          <tbody>
            {shown.map((f) => (
              <tr key={f.family ?? ''}>
                <td>{f.family ?? 'Products without a family'}</td>
                <td>
                  {f.pilots.map((t) => (
                    <div key={t.task_id}>
                      {t.database && t.chat_id ? (
                        <button
                          className="link-btn"
                          aria-label={`Open the pilot ${t.product ?? t.database}`}
                          onClick={() => onOpen(t.database!, t.chat_id!)}
                        >
                          {t.product ?? t.database}
                        </button>
                      ) : (
                        (t.product ?? 'a product')
                      )}
                    </div>
                  ))}
                </td>
                <td className="orch-num">
                  {f.pilots.map((t) => (
                    <div key={t.task_id}>{t.self_score ?? '–'}</div>
                  ))}
                </td>
                <td className="orch-fam-finding">
                  {blockingOf(f) ? (
                    f.pilots.flatMap((t) =>
                      (t.blocking ?? []).map((text, i) => (
                        <ClampText
                          key={`${t.task_id}-${i}`}
                          text={f.pilots.length > 1 ? `${t.product ?? 'A pilot'}: ${text}` : text}
                          lines={2}
                          what={`a blocking finding of ${t.product ?? 'a pilot'}`}
                        />
                      ))
                    )
                  ) : (
                    <span className="orch-muted">none</span>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {shown.length < released.length ? (
        <div className="orch-more">
          <button className="link-btn orch-quiet-link" onClick={() => setAll(true)}>
            Show all {released.length} families
          </button>
        </div>
      ) : null}
    </section>
  )
}
