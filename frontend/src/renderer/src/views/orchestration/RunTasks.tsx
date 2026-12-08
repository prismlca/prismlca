/**
 * The products of a run with what became of each, a page at a time and filtered by where they stand: its
 * role (a pilot built first in its family, or a follower after the family's release, with how its model
 * started), its state, its model, the attempts and money spent, and the note that says why it needs
 * attention. A product with a model opens it with its chat; one that has not ended can be taken over, which
 * ends it for the run and leaves its model to you.
 */
import { useEffect, useState } from 'react'

import Pager from './Pager'
import { MODEL_STATE_LABEL, TASK_STATE, runApi, usd, type RunTask, type TaskShow } from './runApi'
import { OUTCOME_LABEL } from './workOrderText'

const PAGE = 100

/** The filter buttons over the table, with the task states each one counts (backend runs.py `SHOW`). */
const SHOWS: Array<{ key: TaskShow; label: string; states: string[] | null }> = [
  { key: 'all', label: 'All', states: null },
  { key: 'working', label: 'Working', states: ['provisioning', 'running', 'gating', 'publishing'] },
  { key: 'attention', label: 'Need you', states: ['waiting_for_decision', 'needs_attention', 'failed'] },
  { key: 'waiting', label: 'Waiting', states: ['queued', 'interrupted'] },
  { key: 'finished', label: 'Finished', states: ['finished'] },
  { key: 'other', label: 'Taken over or cancelled', states: ['taken_over', 'cancelled'] }
]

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
  runId: string
  /** The run's tasks per state, for the filter buttons. */
  counts: Record<string, number>
  /** Changes whenever the run was read again: the page on screen is read again too. */
  version: string
  /** Whether the run has ended (done or cancelled): nothing is taken over from it any more. */
  ended: boolean
  onOpen: (database: string, chatId: string) => void
  onTakeOver: (taskId: string, product: string) => void
}

export default function RunTasks({ runId, counts, version, ended, onOpen, onTakeOver }: Props): JSX.Element {
  const [show, setShow] = useState<TaskShow>('all')
  const [q, setQ] = useState('')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<{ tasks: RunTask[]; total: number } | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    setOffset(0)
  }, [runId, show, q])

  useEffect(() => {
    let live = true
    const t = setTimeout(
      () =>
        void runApi
          .tasks(runId, { show, q, offset, limit: PAGE })
          .then((res) => {
            if (!live) return
            setPage(res)
            setError(null)
          })
          .catch((e: unknown) => live && setError(e instanceof Error ? e.message : String(e))),
      q ? 250 : 0
    )
    return () => {
      live = false
      clearTimeout(t)
    }
  }, [runId, show, q, offset, version])

  const count = (states: string[] | null): number =>
    states
      ? states.reduce((n, s) => n + (counts[s] ?? 0), 0)
      : Object.values(counts).reduce((a, b) => a + b, 0)

  return (
    <>
      <div className="orch-filters">
        <div className="seg" role="group" aria-label="Which products of the run">
          {SHOWS.map((f) => {
            const n = count(f.states)
            return f.key === 'all' || n ? (
              <button
                key={f.key}
                className={`seg-btn${show === f.key ? ' on' : ''}`}
                aria-pressed={show === f.key}
                onClick={() => setShow(f.key)}
              >
                {f.label} ({n.toLocaleString('en')})
              </button>
            ) : null
          })}
        </div>
        <input
          className="orch-input"
          type="search"
          aria-label="Search the run's products"
          placeholder="Search product name"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
      </div>
      {error ? <p className="wb-error">{error}</p> : null}
      <RunTaskTable tasks={page?.tasks ?? []} ended={ended} onOpen={onOpen} onTakeOver={onTakeOver} />
      {page && !page.tasks.length ? <p className="empty">No product here.</p> : null}
      <Pager offset={offset} limit={PAGE} total={page?.total ?? 0} what="products" onPage={setOffset} />
    </>
  )
}

function RunTaskTable({
  tasks,
  ended,
  onOpen,
  onTakeOver
}: Pick<Props, 'ended' | 'onOpen' | 'onTakeOver'> & { tasks: RunTask[] }): JSX.Element {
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
                  <span className="orch-chip" title="What became of its model in this run">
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
