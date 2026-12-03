/**
 * The short report's leading indicator: a pick puts the default first until the author chooses one by
 * hand (lib/report/indicatorOrder), and the choice is remembered with the picks. Picks kept from before
 * the flag existed may have had their lead set by hand, so they count as chosen until the flag is set.
 */
import { keysAfterPick, withLead } from '../../lib/report/indicatorOrder'
import { usePersisted } from '../../lib/persist'
import type { PickerMethod } from '../../components/IndicatorPicker'

export default function useShortReportLead(
  picked: string[],
  methods: PickerMethod[],
  onPicked: (keys: string[]) => void
): { pick: (next: string[]) => void; choose: (key: string) => void } {
  const [stored, setStored] = usePersisted<boolean | null>('prism.report.leadChosen', null)
  const chosen = stored ?? picked.length > 0
  return {
    pick: (next) => {
      const after = keysAfterPick(picked, next, chosen, methods)
      // Stored on every pick that settles it, the first one included: left at null, the picks it just
      // made would count as chosen by the rule for old picks above.
      if (after.chosen !== stored) setStored(after.chosen)
      onPicked(after.keys)
    },
    choose: (key) => {
      setStored(true)
      onPicked(withLead(picked, key))
    }
  }
}
