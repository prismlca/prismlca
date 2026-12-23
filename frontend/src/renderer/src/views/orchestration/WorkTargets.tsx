/**
 * A work order's targets: for each product what the dry run found — its verdict and every step with the value
 * it holds now and is to hold — and, once the order has run, what the target came to. An ambiguous target
 * takes a person's answer here (one of the candidates, the AI worker, or skip); a changed one can be put back
 * from the backup taken before it was touched. A page at a time, filtered by verdict or outcome.
 */
import { useEffect, useState } from 'react'

import type { ConfirmSpec } from '../ConfirmDialog'
import Pager from './Pager'
import { LeftOut, RecheckAnswers, RecheckEntries } from './RecheckEntries'
import { workOrderApi, type Outcome, type Verdict, type WorkOrder, type WorkTarget } from './workOrderApi'
import { OUTCOME_LABEL, opText, scoreText, verdictLabels } from './workOrderText'

const PAGE = 100

interface Props {
  order: WorkOrder
  onOrder: (order: WorkOrder) => void
  onReload: () => void
  onConfirm: (spec: ConfirmSpec) => void
  onError: (message: string) => void
}

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

function Answer({
  order,
  t,
  onOrder,
  onError
}: Omit<Props, 'onReload' | 'onConfirm'> & { t: WorkTarget }): JSX.Element {
  const options = t.question?.options ?? []
  const [pick, setPick] = useState(0)
  const name = t.product_name ?? t.product_id
  const send = (choice: NonNullable<WorkTarget['choice']>): void => {
    workOrderApi
      .answer(order.id, t.product_id, choice)
      .then(onOrder)
      .catch((e: unknown) => onError(message(e)))
  }
  return (
    <div className="orch-wo-answer">
      {(t.question?.inputs ?? []).map((i, n) => (
        <span key={n} className="hint-sm">
          Step {i.step + 1}, {i.label ?? i.uid}: {i.why}
        </span>
      ))}
      {t.question?.why && !t.question.inputs.length ? (
        <span className="hint-sm">{t.question.why}</span>
      ) : null}
      {t.choice ? (
        <span className="hint-sm">
          Answered:{' '}
          {t.choice.kind === 'option'
            ? `${t.choice.database} / ${t.choice.code}`
            : t.choice.kind === 'agent'
              ? 'the AI worker decides'
              : 'skip'}
        </span>
      ) : null}
      <div className="orch-wo-row">
        {options.length ? (
          <>
            <select
              className="orch-select"
              aria-label={`Candidate for ${name}`}
              value={pick}
              onChange={(e) => setPick(Number(e.target.value))}
            >
              {options.map((o, n) => (
                <option key={`${o.database}/${o.code}`} value={n}>
                  {o.name ?? o.code} ({o.location ?? '?'}
                  {o.unit ? `, ${o.unit}` : ''})
                </option>
              ))}
            </select>
            <button
              className="btn sm"
              aria-label={`Use this candidate for ${name}`}
              onClick={() =>
                send({ kind: 'option', database: options[pick].database, code: options[pick].code })
              }
            >
              Use
            </button>
          </>
        ) : null}
        <button
          className="btn sm"
          aria-label={`Hand ${name} to the AI worker`}
          onClick={() => send({ kind: 'agent' })}
        >
          AI worker
        </button>
        <button className="btn sm" aria-label={`Skip ${name}`} onClick={() => send({ kind: 'skip' })}>
          Skip
        </button>
      </div>
    </div>
  )
}

export default function WorkTargets(props: Props): JSX.Element {
  const { order, onReload, onConfirm, onError } = props
  const [restoring, setRestoring] = useState<string | null>(null)
  /** "" every target, "v:<verdict>" one verdict, "o:<outcome>" one outcome, "p:<standing>" what a pre-check came to. */
  const [show, setShow] = useState('')
  const [q, setQ] = useState('')
  const [offset, setOffset] = useState(0)
  const [page, setPage] = useState<{ targets: WorkTarget[]; total: number } | null>(null)

  useEffect(() => {
    setOffset(0)
  }, [order.id, show, q])

  // Read again whenever the order was (a new object after every change), at the page shown.
  useEffect(() => {
    let live = true
    const t = setTimeout(
      () =>
        void workOrderApi
          .targets(order.id, {
            verdict: show.startsWith('v:') ? (show.slice(2) as Verdict) : undefined,
            outcome: show.startsWith('o:') ? (show.slice(2) as Outcome) : undefined,
            precheck: show.startsWith('p:') ? (show.slice(2) as 'nothing' | 'work') : undefined,
            q,
            offset,
            limit: PAGE
          })
          .then((res) => live && setPage(res))
          .catch((e: unknown) => live && onError(message(e))),
      q ? 250 : 0
    )
    return () => {
      live = false
      clearTimeout(t)
    }
    // onError is the parent's setter; the page follows the order and the filter.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [order, show, q, offset])

  const restore = (t: WorkTarget): void => {
    const name = t.product_name ?? t.product_id
    onConfirm({
      title: `Put “${t.model}” back?`,
      message:
        `The model of ${name} goes back to how it was before this work order touched it, in place. What was ` +
        'changed in it since is backed up first. Refused if the model was renamed.',
      confirmLabel: 'Restore',
      danger: true,
      onConfirm: () => {
        setRestoring(t.product_id)
        void window.prism.orchestration
          .restoreBackup(t.backup!.id)
          .then((r) => ('error' in r ? onError(r.error) : undefined))
          .finally(() => {
            setRestoring(null)
            onReload()
          })
      }
    })
  }

  if (!order.targets_total) return <p className="empty">No dry run yet.</p>
  const targets = page?.targets ?? order.targets
  const answering = (t: WorkTarget): boolean =>
    t.verdict === 'ambiguous' &&
    order.plan !== null &&
    (order.state === 'draft' || t.task?.outcome === 'needs_decision')
  return (
    <div className="orch-table-wrap">
      <div className="orch-filters">
        <select
          className="orch-select"
          aria-label="Which targets"
          value={show}
          onChange={(e) => setShow(e.target.value)}
        >
          <option value="">Every target ({order.targets_total.toLocaleString('en')})</option>
          {(Object.entries(order.counts.verdict) as Array<[Verdict, number]>).map(([v, n]) => (
            <option key={v} value={`v:${v}`}>
              Dry run: {verdictLabels(order)[v]} ({n.toLocaleString('en')})
            </option>
          ))}
          {(Object.entries(order.counts.outcome) as Array<[Outcome, number]>).map(([o, n]) => (
            <option key={o} value={`o:${o}`}>
              Result: {OUTCOME_LABEL[o]} ({n.toLocaleString('en')})
            </option>
          ))}
          {order.precheck && order.precheck.nothing + order.precheck.work ? (
            <>
              <option value="p:nothing">Pre-check: nothing to change ({order.precheck.nothing})</option>
              <option value="p:work">Pre-check: something to do or unclear ({order.precheck.work})</option>
            </>
          ) : null}
        </select>
        <input
          className="orch-input"
          type="search"
          aria-label="Search targets"
          placeholder="Search product or model"
          value={q}
          onChange={(e) => setQ(e.target.value)}
        />
      </div>
      <table className="orch-table" aria-label="Targets">
        <thead>
          <tr>
            <th>Product</th>
            <th>Model</th>
            <th>Dry run</th>
            <th>Result</th>
          </tr>
        </thead>
        <tbody>
          {targets.map((t) => {
            const lead = t.task?.report?.lead
            return (
              <tr key={t.product_id}>
                <td className="orch-name">{t.product_name ?? t.product_id}</td>
                <td>{t.model ?? <i>none</i>}</td>
                <td>
                  <b>{t.choice?.kind === 'precheck' ? 'Left out' : verdictLabels(order)[t.verdict]}</b>
                  {t.ops.length ? (
                    <ul className="orch-wo-ops">
                      {t.ops.map((o) => (
                        <li key={o.seq}>{opText(o)}</li>
                      ))}
                    </ul>
                  ) : null}
                  {(t.detail ?? [])
                    .filter((d) => d.note || d.not_found?.length)
                    .map((d, n) => (
                      <span key={n} className="hint-sm">
                        {d.note ?? d.not_found?.join('; ')}
                      </span>
                    ))}
                  {t.entries ? <RecheckEntries entries={t.entries} precheck={t.precheck} /> : null}
                  {t.choice?.kind === 'precheck' ? (
                    <LeftOut order={order} target={t} onOrder={props.onOrder} onError={onError} />
                  ) : null}
                  {answering(t) ? <Answer {...props} t={t} /> : null}
                </td>
                <td>
                  {t.task?.outcome ? (
                    <>
                      <b>{OUTCOME_LABEL[t.task.outcome]}</b>
                      {lead && lead.before !== lead.after ? (
                        <span className="hint-sm">
                          {' '}
                          lead indicator {scoreText(lead.before)} → {scoreText(lead.after)}
                        </span>
                      ) : null}
                      {t.task.note ? <span className="hint-sm">{t.task.note}</span> : null}
                      {t.answers ? <RecheckAnswers answers={t.answers} /> : null}
                    </>
                  ) : t.task ? (
                    <span className="hint-sm">{t.task.state.replace(/_/g, ' ')}</span>
                  ) : null}
                  {t.backup?.restored_at ? <span className="hint-sm">Put back from its backup.</span> : null}
                  {t.backup?.freed_at && !t.backup.restored_at ? (
                    <span className="hint-sm" title="Removed to save space after the keeping time">
                      Backup expired.
                    </span>
                  ) : null}
                  {t.backup &&
                  !t.backup.restored_at &&
                  !t.backup.freed_at &&
                  (t.task?.outcome === 'changed' || t.task?.outcome === 'failed') ? (
                    <button
                      className="btn sm"
                      aria-label={`Restore the model of ${t.product_name ?? t.product_id}`}
                      disabled={restoring !== null}
                      onClick={() => restore(t)}
                    >
                      {restoring === t.product_id ? 'Restoring…' : 'Restore'}
                    </button>
                  ) : null}
                </td>
              </tr>
            )
          })}
        </tbody>
      </table>
      {page && !page.targets.length ? <p className="empty">No target here.</p> : null}
      <Pager
        offset={offset}
        limit={PAGE}
        total={page?.total ?? order.targets_total}
        what="targets"
        onPage={setOffset}
      />
    </div>
  )
}
