/**
 * How a model stands against its references, one line per kind: its family's anchor, its supplier value and its
 * family's literature range — off ones in the colour of a problem, ones within in the colour of a pass, the rest
 * (not comparable, another boundary, one study alone) muted.
 */
import type { ReferenceCheck, ReferenceChecks } from './reviewApi'

const LABEL: Record<ReferenceCheck['kind'], string> = {
  anchor: 'Anchor model',
  supplier: 'Supplier value',
  literature: 'Literature range'
}
const ORDER: ReferenceCheck['kind'][] = ['anchor', 'supplier', 'literature']

export default function ReferenceLines({
  checks
}: {
  checks: ReferenceChecks | null | undefined
}): JSX.Element | null {
  const lines = ORDER.map((k) => checks?.[k]).filter((c): c is ReferenceCheck => !!c)
  if (!lines.length) return null
  return (
    <>
      {lines.map((c) => (
        <div key={c.kind} className={`orch-reference-line ${c.state}`}>
          {LABEL[c.kind]}: {c.detail}
        </div>
      ))}
    </>
  )
}
