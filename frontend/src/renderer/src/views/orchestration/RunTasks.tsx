/**
 * The products of a run with what became of each, a page at a time and filtered by where they stand: its
 * role (a pilot built first in its family, or a follower after the family's release, with how its model
 * started), its state, its model, the attempts and money spent, and the note that says why it needs
 * attention. A product with a model opens it with its chat; one that has not ended can be taken over, which
 * ends it for the run and leaves its model to you; one that stopped before any attempt can be tried again.
 */
import { useEffect, useState } from 'react'

import Pager from './Pager'
import {
  groupCount,
  MODEL_STATE_LABEL,
  TASK_GROUPS,
  TASK_STATE,
  runApi,
  usd,
  type RunTask,
  type TaskShow
} from './runApi'
import { OUTCOME_LABEL } from './workOrderText'

const PAGE = 100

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

/** Whether a product stopped before a worker began on it (backend orchestration/task_retry.py). */
const neverBegun = (t: RunTask): boolean => t.state === 'needs_attention' && t.attempts === 0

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
  /** Try a product again that stopped before any attempt; absent where the run offers none. */
  onRetry?: (task: RunTask) => void
}

export default function RunTasks({
  runId,
  counts,
  version,
  ended,
  onOpen,
  onTakeOver,
  onRetry
}: Props): JSX.Element {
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

  return (
    <>
      <div className="orch-filters orch-card-filters">
        <div className="seg" role="group" aria-label="Which products of the run">
          {TASK_GROUPS.map((f) => {
            const n = groupCount(counts, f.states)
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
      <div className="orch-card-table">
        <RunTaskTable
          tasks={page?.tasks ?? []}
          ended={ended}
          onOpen={onOpen}
          onTakeOver={onTakeOver}
          onRetry={onRetry}
        />
      </div>
      {page && !page.tasks.length ? <p className="empty">No product here.</p> : null}
      <Pager offset={offset} limit={PAGE} total={page?.total ?? 0} what="products" onPage={setOffset} />
    </>
  )
}

function RunTaskTable({
  tasks,
  ended,
  onOpen,
  onTakeOver,
  onRetry
}: Pick<Props, 'ended' | 'onOpen' | 'onTakeOver' | 'onRetry'> & { tasks: RunTask[] }): JSX.Element {
  // Most runs end without a note: the column is there only when one of the products has one.
  const notes = tasks.some((t) => t.note)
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
          {notes ? <th>Note</th> : null}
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
                {t.binding_state && MODEL_STATE_LABEL[t.binding_state] ? (
                  <span className={`orch-model ${t.binding_state}`} title={t.stale_reason ?? undefined}>
                    {MODEL_STATE_LABEL[t.binding_state]}
                  </span>
                ) : null}
                {/* A model is named after its product; only another name says anything. */}
                {t.database && t.database !== t.product_name ? (
                  <span className="orch-run-database">{t.database}</span>
                ) : null}
              </td>
              <td className="orch-num">{t.attempts}</td>
              <td className="orch-num">{usd(t.cost_usd)}</td>
              {notes ? (
                <td className="orch-run-tasknote" title={t.note ?? ''}>
                  {t.note ?? ''}
                </td>
              ) : null}
              <td>
                {onRetry && neverBegun(t) ? (
                  <button
                    className="link-btn"
                    aria-label={`Try ${name} again`}
                    title={
                      ended
                        ? 'This run has ended: build this product in a new run'
                        : 'Put this product back in the queue of this run; a paused run takes it after Resume'
                    }
                    onClick={() => onRetry(t)}
                  >
                    Try again
                  </button>
                ) : null}{' '}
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
