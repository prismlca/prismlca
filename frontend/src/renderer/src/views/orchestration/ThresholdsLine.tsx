/**
 * Where yellow and red start, for the portfolio: a value applies when its field is left. The thresholds are
 * shown, not built against, so changing them outdates no model.
 */
import { useEffect, useState } from 'react'

import type { Thresholds } from './reviewApi'

interface Props {
  thresholds: Thresholds
  lead: string
  busy?: boolean
  onChange: (t: Thresholds) => void
}

export default function ThresholdsLine({ thresholds, lead, busy, onChange }: Props): JSX.Element {
  const [yellow, setYellow] = useState(String(thresholds.yellow))
  const [red, setRed] = useState(String(thresholds.red))
  useEffect(() => {
    setYellow(String(thresholds.yellow))
    setRed(String(thresholds.red))
  }, [thresholds.yellow, thresholds.red])

  const apply = (): void => {
    const y = Math.round(Number(yellow))
    const r = Math.round(Number(red))
    if (y === thresholds.yellow && r === thresholds.red) return
    if (!Number.isFinite(y) || !Number.isFinite(r) || y < 1 || r > 100 || y >= r) {
      setYellow(String(thresholds.yellow))
      setRed(String(thresholds.red))
      return
    }
    onChange({ yellow: y, red: r })
  }

  return (
    <div className="orch-thresholds" role="group" aria-label="Review thresholds">
      <span className="hint-sm">Review priority 0–100:</span>
      <label>
        yellow from
        <input
          className="orch-input num"
          type="number"
          min={1}
          max={99}
          aria-label="Yellow from"
          disabled={busy}
          value={yellow}
          onChange={(e) => setYellow(e.target.value)}
          onBlur={apply}
          onKeyDown={(e) => e.key === 'Enter' && apply()}
        />
      </label>
      <label>
        red from
        <input
          className="orch-input num"
          type="number"
          min={2}
          max={100}
          aria-label="Red from"
          disabled={busy}
          value={red}
          onChange={(e) => setRed(e.target.value)}
          onBlur={apply}
          onKeyDown={(e) => e.key === 'Enter' && apply()}
        />
      </label>
      {lead ? <span className="hint-sm">· outliers by {lead}, per kg, l, m², m or counted unit</span> : null}
    </div>
  )
}
