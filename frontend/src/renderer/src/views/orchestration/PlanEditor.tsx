/**
 * A work order's change: described in words, and — where it can be — written as a plan of typed steps that
 * the run carries out the same way in every model. A model proposes the plan from the words; the steps read
 * as sentences, and the JSON stays editable for what the sentences cannot show. A change that needs judgement
 * per model goes without a plan: every target then goes to the AI worker with the words.
 */
import { useEffect, useState } from 'react'

import { workOrderApi, type WorkOrder } from './workOrderApi'
import { stepText } from './workOrderText'

type Plan = WorkOrder['plan']

interface Props {
  portfolioId: string
  /** What "Propose a plan" adds to its label: the model and about what it costs (estimateText.ts). */
  estimate?: string
  intent: string
  plan: Plan
  ambiguous: WorkOrder['ambiguous']
  disabled?: boolean
  onIntent: (text: string) => void
  /** A plan, or null to go without one. */
  onPlan: (plan: Plan) => void
  onAmbiguous: (mode: WorkOrder['ambiguous']) => void
}

export default function PlanEditor(p: Props): JSX.Element {
  const [asking, setAsking] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const [json, setJson] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => setJson(null), [p.plan])

  const propose = (): void => {
    setAsking(true)
    setNote(null)
    void window.prism.orchestration
      .suggestPlan(p.portfolioId, p.intent)
      .then((s) => {
        if ('plan' in s) {
          p.onPlan(s.plan as Plan)
          setNote(s.note ? `The proposal was refused: ${s.note}` : null)
        } else
          setNote(
            'none' in s
              ? `No plan proposed: ${s.none} You can hand every target to the AI worker instead.`
              : s.error
          )
      })
      .finally(() => setAsking(false))
  }

  const applyJson = (): void => {
    if (json === null) return
    let parsed: unknown
    try {
      parsed = JSON.parse(json)
    } catch {
      setError('The plan is not valid JSON.')
      return
    }
    workOrderApi
      .checkPlan(parsed)
      .then((r) => {
        setError(null)
        p.onPlan(r.plan)
      })
      .catch((e: unknown) => setError(e instanceof Error ? e.message : String(e)))
  }

  const steps = p.plan?.steps ?? []
  return (
    <section className="orch-wo-section" aria-label="What should change">
      <h4>What should change</h4>
      <textarea
        className="orch-input wide"
        aria-label="The change in words"
        rows={2}
        placeholder="e.g. Use French grid electricity instead of German in every model"
        value={p.intent}
        disabled={p.disabled}
        onChange={(e) => p.onIntent(e.target.value)}
      />
      <div className="orch-wo-row">
        <button className="btn sm" disabled={p.disabled || asking || !p.intent.trim()} onClick={propose}>
          {asking ? 'Proposing…' : `Propose a plan${p.estimate ?? ''}`}
        </button>
        <label className="hint-sm">
          Ambiguous targets{' '}
          <select
            className="orch-select"
            aria-label="Ambiguous targets"
            value={p.ambiguous}
            disabled={p.disabled}
            onChange={(e) => p.onAmbiguous(e.target.value as WorkOrder['ambiguous'])}
          >
            <option value="decide">wait for my decision</option>
            <option value="agent">go to the AI worker</option>
          </select>
        </label>
        {p.plan ? (
          <button
            className="btn sm"
            disabled={p.disabled}
            onClick={() => {
              p.onPlan(null)
              p.onAmbiguous('agent')
            }}
          >
            No plan: every target to the AI worker
          </button>
        ) : null}
      </div>
      {note ? <p className="hint-sm">{note}</p> : null}
      {p.plan ? (
        <ol className="orch-wo-steps" aria-label="Plan">
          {steps.map((s, i) => (
            <li key={i}>
              {stepText(s)}
              {!p.disabled && steps.length > 1 ? (
                <button
                  className="link-btn"
                  aria-label={`Remove step ${i + 1}`}
                  onClick={() => p.onPlan({ ...p.plan!, steps: steps.filter((_, n) => n !== i) })}
                >
                  remove
                </button>
              ) : null}
            </li>
          ))}
          {(p.plan.exceptions ?? []).map((x, i) => (
            <li key={`x${i}`} className="hint-sm">
              Every step leaves alone the processes where {x}
            </li>
          ))}
        </ol>
      ) : (
        <p className="hint-sm">
          {p.ambiguous === 'agent' && p.intent.trim()
            ? 'No plan: every target goes to the AI worker with the change in words.'
            : 'No plan yet. Propose one, write it as JSON, or hand every target to the AI worker.'}
        </p>
      )}
      {!p.disabled ? (
        json === null ? (
          <button
            className="link-btn orch-quiet-link"
            onClick={() => setJson(JSON.stringify(p.plan ?? { steps: [] }, null, 2))}
          >
            Edit the plan as JSON
          </button>
        ) : (
          <div className="orch-wo-json">
            <textarea
              className="orch-input wide orch-wo-code"
              aria-label="Plan as JSON"
              rows={8}
              spellCheck={false}
              value={json}
              onChange={(e) => setJson(e.target.value)}
            />
            <div className="orch-wo-row">
              <button className="btn sm" onClick={applyJson}>
                Check and use
              </button>
              <button className="btn sm" onClick={() => setJson(null)}>
                Close
              </button>
            </div>
          </div>
        )
      ) : null}
      {error ? (
        <p className="orch-wo-error" role="alert">
          {error}
        </p>
      ) : null}
    </section>
  )
}
