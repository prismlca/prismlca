/**
 * Whether a batch run researches each pilot family's literature range before its pilots start: once per family
 * without a range that fits the profile, with web search, its cost counted in the run's budget. The range raises the
 * review priority of models far off it and is given to the AI reviewer as orientation; the workers never see it.
 * Switching it never outdates a model (backend basis.py, RUN_ONLY).
 */
import type { ProfileBody } from './api'
import { Row } from './ProfileRow'

interface Props {
  draft: ProfileBody
  apply: (next?: ProfileBody) => Promise<void>
}

export default function ReferenceFields({ draft, apply }: Props): JSX.Element {
  return (
    <>
      <h4>Reference values</h4>
      <Row
        label="Research literature ranges"
        hint="Before the pilots start, an AI model searches the web for published results of each family's kind of product — never a brand or product name — and the program builds a range from the comparable studies. It needs web search in Settings → AI; Build models shows what each family's search is told and what it is expected to cost."
      >
        <input
          type="checkbox"
          aria-label="Research literature ranges"
          checked={draft.reference_research === true}
          onChange={(e) => void apply({ ...draft, reference_research: e.target.checked })}
        />
      </Row>
    </>
  )
}
