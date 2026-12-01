import { useMemo } from 'react'

import { InfoTip } from '../../components/InfoTip'
import { methodKey, type PickerMethod } from '../../components/IndicatorPicker'
import { indicatorLabel, indicatorLabels } from '../../lib/methods'

/**
 * Which of the picked indicators leads the report. The lead is the first indicator, so this only ever
 * reorders: the caller moves the chosen key to the front (`withLead`). With one indicator there is
 * nothing to choose, and the field is not drawn.
 *
 * Named like the picker's chips, over the whole catalogue (V203). Where the picked indicators come from
 * more than one family, the family goes in front — "climate change" alone would then name two options.
 */
export default function LeadIndicatorField({
  methods,
  picked,
  onLead,
  tip
}: {
  methods: PickerMethod[]
  /** Keys as produced by `methodKey`; the first one is the lead. */
  picked: string[]
  onLead: (key: string) => void
  /** What the lead decides in this kind of report, for the hover help. */
  tip: string
}): JSX.Element | null {
  const labels = useMemo(() => indicatorLabels(methods), [methods])
  const byKey = useMemo(() => new Map(methods.map((m) => [methodKey(m.method), m])), [methods])
  if (picked.length < 2) return null
  const families = new Set(picked.map((key) => byKey.get(key)?.method[0] ?? key.split(' / ')[0]))
  const nameOf = (key: string): string => {
    const m = byKey.get(key)
    const [family, ...rest] = m ? m.method : key.split(' / ')
    // An indicator this workspace does not know keeps its stored path, as the picker's chip does.
    const name = m ? indicatorLabel(m.method, labels) || m.name : rest.join(' / ') || key
    return families.size > 1 ? `${family} · ${name}` : name
  }
  return (
    <label className="settings-field lead-field">
      <span>
        Leading indicator
        <InfoTip label="Leading indicator">{tip}</InfoTip>
      </span>
      {/* Named explicitly: the info button sits inside the <label>, and its own name would otherwise be
          folded into the field's computed name. */}
      <select aria-label="Leading indicator" value={picked[0]} onChange={(e) => onLead(e.target.value)}>
        {picked.map((key) => (
          <option key={key} value={key}>
            {nameOf(key)}
          </option>
        ))}
      </select>
    </label>
  )
}
