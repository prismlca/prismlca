/**
 * The mark of a model built as the pilot of its family, beside the product's name: its followers learned from it, so
 * it is the one to check first. The title says of which family, in which run and why it was chosen. Followers carry
 * no mark.
 */
import type { PilotMark } from './api'

export const pilotText = (p: PilotMark): string =>
  [`Built as the pilot of “${p.family}” in the run “${p.run}”.`, p.why].filter(Boolean).join(' ')

export default function PilotChip({ pilot }: { pilot?: PilotMark | null }): JSX.Element | null {
  return pilot ? (
    <span className="orch-chip pilot" title={pilotText(pilot)}>
      Pilot
    </span>
  ) : null
}
