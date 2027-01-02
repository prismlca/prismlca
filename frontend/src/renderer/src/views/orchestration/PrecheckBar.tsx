/**
 * The pre-check in the dry run of a knowledge re-check: the button that asks a model which targets would change at
 * all, its progress, and what it came to. It costs money, so a click first says how many models it asks about, with
 * which model and for about how much; the requests go out on the second. What it says is advice until a person leaves
 * the models with nothing to change out: they get no worker at the start, and until then a click takes it back.
 */
import { useEffect, useRef, useState } from 'react'

import { StopIcon } from '../../components/icons'
import type { ConfirmSpec } from '../ConfirmDialog'
import { costPhrase } from './estimateText'
import { affectedModels } from './workOrderText'
import { dismissPrecheck, startPrecheck, stopPrecheck, usePrecheckRun } from './precheckRun'
import { workOrderApi, type WorkOrder } from './workOrderApi'

interface Props {
  order: WorkOrder
  /** Another action of the work order runs, or its draft changed since the dry run. */
  disabled: boolean
  /** The provider the requests go to, by name. */
  provider: string | undefined
  onConfirm: (spec: ConfirmSpec) => void
  onOrder: (order: WorkOrder) => void
  onReload: () => void
  /** Leaves out the models with nothing to change and asks to start the others. */
  onUpdate: () => void
  onError: (message: string) => void
}

const models = (n: number): string => (n === 1 ? '1 model' : `${n.toLocaleString('en')} models`)

export default function PrecheckBar(props: Props): JSX.Element | null {
  const { order, disabled, provider, onConfirm, onOrder, onReload, onUpdate, onError } = props
  const run = usePrecheckRun()
  const [asking, setAsking] = useState(false)
  const [leaving, setLeaving] = useState(false)
  const mine = run.orderId === order.id
  const busy = run.running && mine

  // One ended: its verdicts are in the order now.
  const was = useRef(busy)
  useEffect(() => {
    if (was.current && !busy) onReload()
    was.current = busy
    // Only its end is news; the callback changes with every render of the parent.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [busy])

  const p = order.precheck
  if (!p || !order.dry_run.at) return null
  const checked = p.nothing + p.work
  const draft = order.state === 'draft'
  if (!draft && !checked) return null

  const ask = (): void => {
    setAsking(true)
    window.prism.orchestration
      .estimatePrecheck(order.id)
      .then((e) => {
        if (e.error) return onError(e.error)
        const cost = costPhrase(e.usd)
        onConfirm({
          title: `Pre-check ${models(e.targets)} with AI?`,
          message:
            `${e.modelLabel} reads each model with its product data and its open knowledge entries, and says which ` +
            `entries would change it. ${cost ? `It costs ${cost}` : 'Its price is not known here'}` +
            `${provider ? `; ${provider} bills you for it` : ''}. It stops at the cost limit for one run ` +
            '(Settings → AI → Limits). It changes no model and leaves none out by itself: that is your choice afterwards.',
          confirmLabel: 'Pre-check',
          onConfirm: () => void startPrecheck(order.id)
        })
      })
      .catch((e: unknown) => onError(e instanceof Error ? e.message : String(e)))
      .finally(() => setAsking(false))
  }

  const leaveOut = (out: boolean): void => {
    setLeaving(true)
    workOrderApi
      .leaveOut(order.id, out)
      .then(onOrder)
      .catch((e: unknown) => onError(e instanceof Error ? e.message : String(e)))
      .finally(() => setLeaving(false))
  }

  const affected = affectedModels(order)
  const still = disabled || leaving || busy || !order.dry_run_current
  const advice = p.left_out
    ? ` ${models(p.left_out)} left out: Start gives ${p.left_out === 1 ? 'it' : 'them'} no AI worker and counts ` +
      `${p.left_out === 1 ? 'its' : 'their'} entries as seen by the pre-check, until the model, its product data, ` +
      'its family or the entry changes.'
    : ' Advice only: Start still hands every target to the AI worker.'

  return (
    <div className="orch-wo-row" role="group" aria-label="Pre-check">
      {checked ? (
        <span className="hint-sm">
          Pre-check: nothing to change in {models(p.nothing)}, something to do or unclear in {p.work}
          {p.open ? `, ${p.open} not checked` : ''}
          {p.spent_usd ? ` · $${p.spent_usd.toFixed(2)} spent` : ''}.{draft ? advice : ''}
        </span>
      ) : (
        <span className="hint-sm">
          Before you start, a model can say which of these entries would change anything. Advice only.
        </span>
      )}
      <span className="spacer" />
      {draft && p.can_leave_out ? (
        <button
          className="btn sm"
          disabled={still}
          title="Start gives them no AI worker"
          onClick={() => leaveOut(true)}
        >
          Leave {p.left_out ? models(p.can_leave_out).replace(' ', ' more ') : models(p.can_leave_out)} out
        </button>
      ) : null}
      {affected ? (
        <button
          className="btn sm primary"
          disabled={still}
          title="Leaves the models with nothing to change out and starts the AI worker on the others; asks first"
          onClick={onUpdate}
        >
          Update the{' '}
          {affected === 1 ? '1 affected model' : `${affected.toLocaleString('en')} affected models`}…
        </button>
      ) : null}
      {draft && p.left_out ? (
        <button className="btn sm" disabled={still} onClick={() => leaveOut(false)}>
          Check all again
        </button>
      ) : null}
      {busy ? (
        <>
          <span className="orch-progress" role="status">
            Pre-checking… {run.progress ? `${run.progress.done} of ${run.progress.total}` : ''}
          </span>
          <button className="btn sm ico-label" aria-label="Stop the pre-check" onClick={stopPrecheck}>
            <StopIcon /> Stop
          </button>
        </>
      ) : draft && p.open ? (
        <button
          className="btn sm"
          disabled={disabled || asking || run.running || !order.dry_run_current}
          title={
            run.running
              ? 'Another work order is being pre-checked.'
              : 'Says first how many models it asks about and what that costs'
          }
          onClick={ask}
        >
          {asking ? 'Estimating…' : checked ? `Pre-check the other ${p.open} with AI…` : 'Pre-check with AI…'}
        </button>
      ) : null}
      {mine && run.outcome && !run.running ? (
        <div className="wb-note orch-outcome" onClick={dismissPrecheck}>
          {run.outcome}
        </div>
      ) : null}
    </div>
  )
}
