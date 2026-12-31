/**
 * The products the working run has in hand now, one row per worker: what each is doing and since when,
 * what it has spent, a click into its model and chat (the chat shows the worker's turn live), and Take over;
 * below them, the products the budget holds back for now.
 */
import type { RunLive } from '../../../../shared/orchestration'
import { WORKER_STEP_LABEL, usd } from './runApi'

interface Props {
  live: RunLive
  now: number
  onOpen: (database: string, chatId: string) => void
  onTakeOver: (taskId: string, product: string) => void
}

const since = (ms: number): string => {
  const s = Math.max(0, Math.round(ms / 1000))
  return s < 60 ? `${s} s` : `${Math.floor(s / 60)} min ${s % 60} s`
}

export default function RunWorkers({ live, now, onOpen, onTakeOver }: Props): JSX.Element {
  return (
    <section className="orch-card" aria-label="Products being built">
      <div className="orch-card-head">
        <h4>Being built now</h4>
        <span className="orch-card-count">
          {live.products.length} product{live.products.length === 1 ? '' : 's'} in hand
        </span>
      </div>
      {live.products.length === 0 ? (
        <p className="orch-card-hint">No product in hand right now.</p>
      ) : (
        <div className="orch-card-table">
          <table className="orch-table">
            <thead>
              <tr>
                <th>Product</th>
                <th>Step</th>
                <th className="orch-num">For</th>
                <th className="orch-num">Cost</th>
                <th />
              </tr>
            </thead>
            <tbody>
              {live.products.map((w) => (
                <tr key={w.taskId}>
                  <td className="orch-name">
                    {w.database && w.chatId ? (
                      <button
                        className="link-btn"
                        aria-label={`Open the chat of ${w.product}`}
                        title="Open the model and watch its chat"
                        onClick={() => onOpen(w.database!, w.chatId!)}
                      >
                        {w.product || w.database}
                      </button>
                    ) : (
                      w.product
                    )}
                  </td>
                  <td>
                    <span className="orch-task busy">{WORKER_STEP_LABEL[w.step]}</span>
                  </td>
                  <td className="orch-num">{since(now - w.since)}</td>
                  <td className="orch-num">{usd(w.costUsd)}</td>
                  <td className="orch-num">
                    <button
                      className="btn sm"
                      aria-label={`Take over ${w.product}`}
                      disabled={w.step === 'handing over'}
                      title="Stop this product where it is and make its model yours to edit; the other products go on"
                      onClick={() => onTakeOver(w.taskId, w.product)}
                    >
                      Take over
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      {live.researching?.length ? (
        <p className="orch-card-foot">
          Researching the literature range of {live.researching.join(', ')}. The pilots start once every
          family is done.
        </p>
      ) : null}
      {live.sorting ? (
        <p className="orch-card-foot">
          Sorting knowledge entries by the families they concern: {live.sorting}{' '}
          {live.sorting === 1 ? 'question' : 'questions'} open.
        </p>
      ) : null}
      {live.waitingForBudget.length ? (
        <p className="orch-card-foot">
          Waiting for budget: {live.waitingForBudget.join(', ')}. Each starts once the products being built
          leave room for its cap and margin.
        </p>
      ) : null}
    </section>
  )
}
