/**
 * Which AI models do which job in a batch run, and what the run may spend: the model per role, the cost cap
 * of a pilot and of a follower side by side, the run's budget and how many products it builds at once. None
 * of these reaches a model already built: a change here never outdates one (backend basis.py, RUN_ONLY).
 */
import { MAX_WORKERS } from '../../../../shared/orchestration'
import { successorOf } from '../../../../shared/retiredModels'
import type { ProfileBody } from './api'
import { Row } from './ProfileRow'

const ROLES: { key: keyof ProfileBody['roles'] & string; label: string; hint?: string }[] = [
  {
    key: 'classify',
    label: 'Classification',
    hint: 'Proposes the product families, and sorts which families each knowledge entry concerns.'
  },
  { key: 'pilot', label: 'Pilot models' },
  { key: 'follower', label: 'Following models' },
  {
    key: 'review',
    label: 'AI review',
    hint: 'Checks every model a worker builds before it reaches your review queue.'
  },
  {
    key: 'research',
    label: 'Literature research',
    hint: "Searches the web for each family's literature range, where Reference values asks for it."
  }
]

interface Props {
  draft: ProfileBody
  /** The AI models of the provider in use, for the role choices. */
  offered: { id: string; label: string }[]
  edit: (patch: Partial<ProfileBody>) => void
  apply: (next?: ProfileBody) => Promise<void>
}

export default function BudgetFields({ draft, offered, edit, apply }: Props): JSX.Element {
  const caps = draft.cost_cap_per_product_usd
  const cap = (role: 'pilot' | 'follower', label: string, hint: string): JSX.Element => (
    <Row label={label} hint={hint}>
      <input
        className="orch-input num"
        type="number"
        min={0}
        step={0.5}
        aria-label={`${label.replace(' (USD)', '')} in USD`}
        value={caps[role]}
        onChange={(e) => edit({ cost_cap_per_product_usd: { ...caps, [role]: Number(e.target.value) } })}
        onBlur={() => void apply()}
      />
    </Row>
  )
  // The model a run takes for the role: a profile keeps the id it was saved with, and a retired one runs as its
  // successor. An id the provider does not offer runs on the default.
  const effective = (stored: string | undefined): string => {
    const id = successorOf(stored ?? '', offered)
    return offered.some((m) => m.id === id) ? id : ''
  }
  return (
    <>
      <h4>Models and budget</h4>
      {ROLES.map((r) => (
        <Row key={r.key} label={r.label} hint={r.hint}>
          <select
            className="orch-select"
            aria-label={`${r.label} model`}
            value={effective(draft.roles[r.key])}
            onChange={(e) => void apply({ ...draft, roles: { ...draft.roles, [r.key]: e.target.value } })}
          >
            <option value="">Default</option>
            {offered.map((m) => (
              <option key={m.id} value={m.id}>
                {m.label}
              </option>
            ))}
          </select>
        </Row>
      ))}
      {cap(
        'pilot',
        'Cost cap per pilot (USD)',
        "What building one pilot's model may cost, over all its attempts. Left at 0, the default cap holds; Build models names it."
      )}
      {cap(
        'follower',
        'Cost cap per follower (USD)',
        "What building one follower's model may cost, over all its attempts. With no pilots per family, every product is a follower. Left at 0, a follower gets a pilot's cap."
      )}
      <Row
        label="Budget (USD)"
        hint="For one batch run: a product starts only while the budget still holds its whole cost cap, plus a margin for requests still in flight when the cap trips. 0 sets no budget."
      >
        <input
          className="orch-input num"
          type="number"
          min={0}
          aria-label="Budget in USD"
          value={draft.budget_usd}
          onChange={(e) => edit({ budget_usd: Number(e.target.value) })}
          onBlur={() => void apply()}
        />
      </Row>
      <Row
        label="Products at a time"
        hint={`How many products a batch run builds side by side, 1 to ${MAX_WORKERS}. More is faster and spends faster.`}
      >
        <input
          className="orch-input num"
          type="number"
          min={1}
          max={MAX_WORKERS}
          step={1}
          aria-label="Products at a time"
          value={draft.concurrency}
          onChange={(e) => edit({ concurrency: Math.round(Number(e.target.value)) })}
          onBlur={() => void apply()}
        />
      </Row>
    </>
  )
}
