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
    <section className="orch-board-section" aria-label="Products being built">
      <h4>Being built now</h4>
      {live.products.length === 0 ? (
        <p className="empty">No product in hand right now.</p>
      ) : (
        <ul className="orch-workers">
          {live.products.map((w) => (
            <li key={w.taskId} className="orch-worker">
              {w.database && w.chatId ? (
                <button
                  className="link-btn orch-worker-name"
                  aria-label={`Open the chat of ${w.product}`}
                  title="Open the model and watch its chat"
                  onClick={() => onOpen(w.database!, w.chatId!)}
                >
                  {w.product || w.database}
                </button>
              ) : (
                <span className="orch-worker-name">{w.product}</span>
              )}
              <span className="orch-task busy">{WORKER_STEP_LABEL[w.step]}</span>
              <span className="orch-worker-time">{since(now - w.since)}</span>
              <span className="orch-num">{usd(w.costUsd)}</span>
              <button
                className="btn sm"
                aria-label={`Take over ${w.product}`}
                disabled={w.step === 'handing over'}
                title="Stop this product where it is and make its model yours to edit; the other products go on"
                onClick={() => onTakeOver(w.taskId, w.product)}
              >
                Take over
              </button>
            </li>
          ))}
        </ul>
      )}
      {live.waitingForBudget.length ? (
        <p className="orch-run-note">
          Waiting for budget: {live.waitingForBudget.join(', ')}. Each starts once the products being built
          leave room for its cap and margin.
        </p>
      ) : null}
    </section>
  )
}
