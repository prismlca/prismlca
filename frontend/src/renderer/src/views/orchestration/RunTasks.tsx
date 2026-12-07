/**
 * Every product of a run with what became of it: its role (a pilot built first in its family, or a follower
 * after the family's release, with how its model started), its state, its model, the attempts and money
 * spent, and the note that says why it needs attention. A product with a model opens it with its chat; one
 * that has not ended can be taken over, which ends it for the run and leaves its model to you.
 */
import { MODEL_STATE_LABEL, TASK_STATE, usd, type RunTask } from './runApi'
import { OUTCOME_LABEL } from './workOrderText'

/** A product's role in a few words, and why it got it and how its model started (the cell's title). */
function role(t: RunTask): { label: string; why: string } {
  const start = t.plan?.start
  const label =
    t.role === 'pilot'
      ? 'Pilot'
      : t.role === 'follower'
        ? start?.strategy === 'copy'
          ? 'Follower, copy'
          : 'Follower'
        : ''
  const from = start?.precedent ? ` From: ${start.precedent.database}.` : ''
  const why = [t.plan?.why, start ? `${start.reason}${from}` : ''].filter(Boolean).join(' ')
  return { label, why }
}

/** States a person can still take a product over from. */
const TAKEABLE = new Set([
  'queued',
  'provisioning',
  'running',
  'gating',
  'publishing',
  'waiting_for_decision',
  'interrupted',
  'needs_attention'
])

interface Props {
  tasks: RunTask[]
  /** Whether the run has ended (done or cancelled): nothing is taken over from it any more. */
  ended: boolean
  onOpen: (database: string, chatId: string) => void
  onTakeOver: (taskId: string, product: string) => void
}

export default function RunTasks({ tasks, ended, onOpen, onTakeOver }: Props): JSX.Element {
  return (
    <table className="orch-table orch-run-tasks" aria-label="Products of the batch run">
      <thead>
        <tr>
          <th>Product</th>
          <th>Role</th>
          <th>State</th>
          <th>Model</th>
          <th className="orch-num">Attempts</th>
          <th className="orch-num">Cost</th>
          <th>Note</th>
          <th />
        </tr>
      </thead>
      <tbody>
        {tasks.map((t) => {
          const s = TASK_STATE[t.state] ?? { label: t.state, tone: '' }
          const name = t.product_name ?? t.database ?? 'this product'
          const r = role(t)
          return (
            <tr key={t.id}>
              <td className="orch-name" title={t.product_name ?? ''}>
                {t.database && t.chat_id ? (
                  <button
                    className="link-btn"
                    aria-label={`Open the chat of ${name}`}
                    onClick={() => onOpen(t.database!, t.chat_id!)}
                  >
                    {t.product_name ?? t.database}
                  </button>
                ) : (
                  (t.product_name ?? <i>no name</i>)
                )}
              </td>
              <td className="orch-run-role" title={r.why}>
                {r.label}
              </td>
              <td>
                <span className={`orch-task ${s.tone}`}>{s.label}</span>
                {t.outcome ? (
                  <span className="orch-chip" title="What this work order target came to">
                    {OUTCOME_LABEL[t.outcome]}
                  </span>
                ) : null}
              </td>
              <td title={t.database ?? ''}>
                {t.database ?? ''}
                {t.binding_state && MODEL_STATE_LABEL[t.binding_state] ? (
                  <span className="orch-chip" title={t.stale_reason ?? undefined}>
                    {MODEL_STATE_LABEL[t.binding_state]}
                  </span>
                ) : null}
              </td>
              <td className="orch-num">{t.attempts}</td>
              <td className="orch-num">{usd(t.cost_usd)}</td>
              <td className="orch-run-tasknote" title={t.note ?? ''}>
                {t.note ?? ''}
              </td>
              <td>
                {!ended && TAKEABLE.has(t.state) ? (
                  <button
                    className="link-btn"
                    aria-label={`Take over ${name}`}
                    title="End this product for the run and make its model yours to edit"
                    onClick={() => onTakeOver(t.id, name)}
                  >
                    Take over
                  </button>
                ) : null}
              </td>
            </tr>
          )
        })}
      </tbody>
    </table>
  )
}
