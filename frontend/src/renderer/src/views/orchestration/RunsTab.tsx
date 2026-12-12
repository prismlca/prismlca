/**
 * The Runs tab: the board of the portfolio's batch run — where it stands and what it costs, its operations,
 * the products being built now with a click into each one's chat, the release of its pilots once they are
 * built, what its records say across products (Batch health), and every product of the run.
 */
import { useEffect, useState } from 'react'

import ConfirmDialog, { type ConfirmSpec } from '../ConfirmDialog'
import PilotRelease from './PilotRelease'
import RunBoardHead from './RunBoardHead'
import RunHealth from './RunHealth'
import RunTasks from './RunTasks'
import RunWorkers from './RunWorkers'
import { waitsForRelease } from './runApi'
import { useRunBoard } from './useRunBoard'

interface Props {
  portfolioId: string
  /** Open a model with one of its chats (the Model page, chat in focus). */
  onGoToChat: (database: string, chatId: string) => void
}

export default function RunsTab({ portfolioId, onGoToChat }: Props): JSX.Element {
  const board = useRunBoard(portfolioId, { withHealth: true })
  const { run, live, act } = board
  const [confirm, setConfirm] = useState<ConfirmSpec | null>(null)
  const [now, setNow] = useState(() => Date.now())

  // The clock of each product's step moves without an event.
  useEffect(() => {
    if (!live) return
    const t = setInterval(() => setNow(Date.now()), 1000)
    return () => clearInterval(t)
  }, [live])

  if (!run)
    return (
      <p className="empty">No batch run yet. Select products on the Products tab and choose Build models.</p>
    )

  const orchestration = window.prism.orchestration
  const working = run.id === board.active
  const askTakeOver = (taskId: string, product: string): void =>
    setConfirm({
      title: `Take over “${product}”?`,
      message: working
        ? 'Its turn stops where it is and its checks end; then the model is yours to edit, and the run no longer works on it. The other products go on.'
        : 'The run will not work on it any more; its model is yours to edit.',
      confirmLabel: 'Take over',
      onConfirm: () => void act(() => orchestration.takeOverTask(run.id, taskId))
    })
  const askCancel = (): void =>
    setConfirm({
      title: 'Cancel the rest of this run?',
      message:
        'Products still waiting are cancelled; the ones being built finish their attempt. A new run can take the cancelled products later.',
      confirmLabel: 'Cancel remaining',
      danger: true,
      onConfirm: () => void act(() => orchestration.cancelRun(run.id))
    })

  return (
    <div className="orch-board" role="region" aria-label="Run board">
      <RunBoardHead
        run={run}
        runs={board.runs}
        active={board.active}
        live={live}
        busy={board.busy}
        onChoose={board.choose}
        onPause={() => void act(() => orchestration.pauseRun(run.id))}
        onStopNow={() => void act(() => orchestration.stopRun(run.id))}
        onCancel={askCancel}
        onResume={() => void act(() => orchestration.resumeRun(run.id))}
      />
      {board.error ? (
        <div className="wb-error" onClick={() => board.setError(null)}>
          {board.error}
        </div>
      ) : null}
      {live ? <RunWorkers live={live} now={now} onOpen={onGoToChat} onTakeOver={askTakeOver} /> : null}
      {!working && waitsForRelease(run) ? (
        <PilotRelease
          // A run of its own: what you opened and chose for one run's families is not carried to another's.
          key={run.id}
          portfolioId={portfolioId}
          runId={run.id}
          updatedAt={run.updated_at}
          busy={board.busy}
          blocked={!!board.active}
          onOpen={onGoToChat}
          onRelease={(decisions) => void act(() => orchestration.releasePilots(run.id, decisions))}
        />
      ) : null}
      {board.health ? <RunHealth health={board.health} working={working} /> : null}
      <section className="orch-card">
        <div className="orch-card-head">
          <h4>Products</h4>
          <span className="orch-card-count">{run.total.toLocaleString('en')} in this run</span>
        </div>
        <RunTasks
          runId={run.id}
          counts={run.counts}
          version={`${run.updated_at}|${JSON.stringify(run.counts)}`}
          ended={run.state === 'done' || run.state === 'cancelled'}
          onOpen={onGoToChat}
          onTakeOver={askTakeOver}
        />
      </section>
      {confirm ? <ConfirmDialog spec={confirm} onClose={() => setConfirm(null)} /> : null}
    </div>
  )
}
