/**
 * Why a product has its review priority: the light, the priority out of 100 and each signal that added to
 * it, weightiest first, with what a signal counts listed under it (the open findings, the assumptions). Shown in
 * the review queue and in the product panel.
 */
import { LIGHT_LABEL, SIGNAL_LABEL, type Light, type Reason } from './reviewApi'

export function LightChip({
  light,
  priority
}: {
  light: Light | null
  priority?: number | null
}): JSX.Element | null {
  if (!light) return null
  return (
    <span
      className={`orch-light ${light}`}
      title={priority != null ? `Review priority ${priority} of 100` : undefined}
      aria-label={`${LIGHT_LABEL[light]}${priority != null ? `, priority ${priority}` : ''}`}
    >
      {priority != null ? priority : LIGHT_LABEL[light]}
    </span>
  )
}

export default function ScoreReasons({ reasons }: { reasons: Reason[] | null | undefined }): JSX.Element {
  const shown = [...(reasons ?? [])].sort((a, b) => b.points - a.points)
  if (!shown.length) return <p className="hint-sm">No signal added to its priority.</p>
  return (
    <ul className="orch-reasons" aria-label="Why this priority">
      {shown.map((r, i) => (
        <li key={`${r.signal}-${i}`}>
          <span className="orch-reason-points">{r.points ? `+${r.points}` : ''}</span>
          <div>
            <b>{SIGNAL_LABEL[r.signal] ?? r.signal}</b>
            {r.detail ? <span className="orch-reason-detail"> {r.detail}</span> : null}
            {r.items?.length ? (
              <ul className="orch-reason-items" aria-label={SIGNAL_LABEL[r.signal] ?? r.signal}>
                {r.items.map((it, j) => (
                  <li key={j}>
                    <span className="orch-reason-item-label">{it.label}</span> <span>{it.text}</span>
                  </li>
                ))}
              </ul>
            ) : null}
          </div>
        </li>
      ))}
    </ul>
  )
}
