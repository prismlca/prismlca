/**
 * The processing profile: what the portfolio's models are for and how they are to be built — background
 * database, impact methods, functional unit, boundary, defaults, which sources may be used, which models
 * do which job, and the budget. Every change applies when the field is left and becomes a new revision;
 * a revision never changes afterwards, so a run can always say which profile it followed.
 */
import { useAppSettings } from '../../lib/appSettings'
import ConfirmDialog from '../ConfirmDialog'
import { localTime, type ProfileBody } from './api'
import ConsistencyFields from './ConsistencyFields'
import { Row } from './ProfileRow'
import { useProfile } from './useProfile'

const BOUNDARIES = ['cradle-to-gate', 'cradle-to-grave', 'gate-to-gate']
/** Boundaries that end at the factory gate: the product never travels to the shop inside them. */
const GATE_BOUNDARIES = new Set(['cradle-to-gate', 'gate-to-gate'])
const SOURCES = ['product data', 'knowledge base', 'background database', 'web research']
const ROLES: { key: keyof ProfileBody['roles']; label: string }[] = [
  { key: 'classify', label: 'Classification' },
  { key: 'pilot', label: 'Pilot models' },
  { key: 'follower', label: 'Following models' },
  { key: 'review', label: 'Review' }
]

export default function ProfileTab({ portfolioId }: { portfolioId: string }): JSX.Element {
  const provider = useAppSettings().provider ?? 'openrouter'
  const {
    state,
    draft,
    setDraft,
    apply,
    backgrounds,
    families,
    models,
    error,
    clearError,
    question,
    clearQuestion
  } = useProfile(portfolioId)

  if (!draft || !state) return <p className="empty">{error ?? 'Loading…'}</p>

  const edit = (patch: Partial<ProfileBody>): void => setDraft({ ...draft, ...patch })
  const text = (value: string, set: (v: string) => void, label: string, wide = false): JSX.Element => (
    <input
      className={`orch-input${wide ? ' wide' : ''}`}
      aria-label={label}
      value={value}
      onChange={(e) => set(e.target.value)}
      onBlur={() => void apply()}
    />
  )
  const family = families.find((f) => f.family === draft.method_family)
  const chosen = new Set(draft.methods.map((m) => m.join(' / ')))
  const offered = models.filter((m) => (m.provider ?? 'openrouter') === provider)

  return (
    <div className="orch-profile">
      <p className="orch-rev">
        Revision {state.rev || 'none yet'}
        {state.history[0] ? ` · ${localTime(state.history[0].created_at)}` : ''}
      </p>
      {state.warnings.map((w) => (
        <div key={w} className="wb-note">
          {w}
        </div>
      ))}
      {error ? (
        <div className="wb-error" onClick={clearError}>
          {error}
        </div>
      ) : null}

      <h4>Goal</h4>
      <Row label="Purpose" hint="What the footprints are for: screening, a label, a customer request.">
        <textarea
          className="orch-input wide"
          aria-label="Purpose"
          rows={2}
          value={draft.purpose}
          onChange={(e) => edit({ purpose: e.target.value })}
          onBlur={() => void apply()}
        />
      </Row>
      <Row label="Functional unit">
        {text(
          draft.functional_unit.primary,
          (v) => edit({ functional_unit: { ...draft.functional_unit, primary: v } }),
          'Functional unit'
        )}
      </Row>
      <Row label="Second reference" hint="Results are also given per this unit.">
        {text(
          draft.functional_unit.secondary,
          (v) => edit({ functional_unit: { ...draft.functional_unit, secondary: v } }),
          'Second reference'
        )}
      </Row>
      <Row label="System boundary">
        <select
          className="orch-select"
          value={draft.boundary}
          onChange={(e) => void apply({ ...draft, boundary: e.target.value })}
        >
          {BOUNDARIES.map((b) => (
            <option key={b}>{b}</option>
          ))}
        </select>
      </Row>
      <Row label="Life-cycle stages" hint="Separated by commas.">
        <input
          className="orch-input wide"
          aria-label="Life-cycle stages"
          defaultValue={draft.stages.join(', ')}
          // The field keeps its own text while it is edited; a new revision or a draft put back (Cancel on
          // "Make models outdated?") starts it again from the stored stages.
          key={`stages-${state.rev}-${draft.stages.join('\n')}`}
          onBlur={(e) =>
            void apply({
              ...draft,
              stages: e.target.value
                .split(',')
                .map((s) => s.trim())
                .filter(Boolean)
            })
          }
        />
      </Row>

      <h4>Data and methods</h4>
      <Row label="Background database">
        <select
          className="orch-select"
          value={draft.background.database}
          onChange={(e) => void apply({ ...draft, background: { database: e.target.value } })}
        >
          <option value="">Choose…</option>
          {backgrounds.map((b) => (
            <option key={b}>{b}</option>
          ))}
        </select>
      </Row>
      <Row label="Method family">
        <select
          className="orch-select"
          value={draft.method_family}
          onChange={(e) => void apply({ ...draft, method_family: e.target.value, methods: [] })}
        >
          <option value="">Choose…</option>
          {families.map((f) => (
            <option key={f.family}>{f.family}</option>
          ))}
        </select>
      </Row>
      {family ? (
        <Row label="Indicators" hint="None ticked: every indicator of the family." group>
          <span className="orch-checks">
            {family.methods.map((m) => (
              <label key={m.method.join('/')} className="orch-toggle">
                <input
                  type="checkbox"
                  checked={chosen.has(m.method.join(' / '))}
                  onChange={(e) =>
                    void apply({
                      ...draft,
                      methods: e.target.checked
                        ? [...draft.methods, m.method]
                        : draft.methods.filter((x) => x.join(' / ') !== m.method.join(' / '))
                    })
                  }
                />
                {m.name}
              </label>
            ))}
          </span>
        </Row>
      ) : null}
      <Row label="Electricity">
        {text(draft.electricity, (v) => edit({ electricity: v }), 'Electricity', true)}
      </Row>
      <Row label="Country of sale">
        {text(draft.country_of_sale, (v) => edit({ country_of_sale: v }), 'Country of sale')}
      </Row>
      <Row
        label="Distribution"
        hint={
          GATE_BOUNDARIES.has(draft.boundary)
            ? `Not used: distribution lies outside a ${draft.boundary} boundary, so the AI leaves it out.`
            : 'Distance in km and the transport mode, unless a product says otherwise.'
        }
        group
      >
        <span className="orch-pair">
          <input
            className="orch-input num"
            type="number"
            min={0}
            aria-label="Distribution distance in km"
            value={draft.transport_defaults.distribution_km}
            onChange={(e) =>
              edit({
                transport_defaults: { ...draft.transport_defaults, distribution_km: Number(e.target.value) }
              })
            }
            onBlur={() => void apply()}
          />
          {text(
            draft.transport_defaults.mode,
            (v) => edit({ transport_defaults: { ...draft.transport_defaults, mode: v } }),
            'Transport mode'
          )}
        </span>
      </Row>
      <Row label="Allowed sources" group>
        <span className="orch-checks">
          {SOURCES.map((s) => (
            <label key={s} className="orch-toggle">
              <input
                type="checkbox"
                checked={draft.allowed_sources.includes(s)}
                onChange={(e) => {
                  const allowed = e.target.checked
                    ? [...draft.allowed_sources, s]
                    : draft.allowed_sources.filter((x) => x !== s)
                  void apply({
                    ...draft,
                    allowed_sources: allowed,
                    web_research: allowed.includes('web research')
                  })
                }}
              />
              {s}
            </label>
          ))}
        </span>
      </Row>

      <h4>Models and budget</h4>
      {ROLES.map((r) => (
        <Row key={r.key} label={r.label}>
          <select
            className="orch-select"
            value={offered.some((m) => m.id === draft.roles[r.key]) ? draft.roles[r.key] : ''}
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
      <Row
        label="Cost cap per pilot (USD)"
        hint="What building one pilot's model may cost, over all its attempts."
      >
        <input
          className="orch-input num"
          type="number"
          min={0}
          step={0.5}
          aria-label="Cost cap per pilot in USD"
          value={draft.cost_cap_per_product_usd.pilot}
          onChange={(e) =>
            edit({
              cost_cap_per_product_usd: { ...draft.cost_cap_per_product_usd, pilot: Number(e.target.value) }
            })
          }
          onBlur={() => void apply()}
        />
      </Row>
      <Row
        label="Budget (USD)"
        hint="For one batch run: a product starts only while the budget still holds its whole cost cap, plus a margin for requests still in flight when the cap trips."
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
        hint="How many products a batch run builds side by side, 1 to 8. More is faster and spends faster."
      >
        <input
          className="orch-input num"
          type="number"
          min={1}
          max={8}
          step={1}
          aria-label="Products at a time"
          value={draft.concurrency}
          onChange={(e) => edit({ concurrency: Math.round(Number(e.target.value)) })}
          onBlur={() => void apply()}
        />
      </Row>
      <Row label="Review" hint="Whether a person reviews each model before it counts as done.">
        <select
          className="orch-select"
          value={draft.done.review}
          onChange={(e) =>
            void apply({
              ...draft,
              done: { ...draft.done, review: e.target.value as 'required' | 'optional' }
            })
          }
        >
          <option value="required">required</option>
          <option value="optional">optional</option>
        </select>
      </Row>
      <ConsistencyFields draft={draft} edit={edit} apply={apply} />
      {question ? <ConfirmDialog spec={question} onClose={clearQuestion} /> : null}
    </div>
  )
}
