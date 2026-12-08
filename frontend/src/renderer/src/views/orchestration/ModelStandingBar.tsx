/**
 * The bar above the canvas while the open model is one a batch run built and that waits for review or is
 * accepted. Any change to such a model outside a run marks it outdated at once (backend
 * orchestration/bindings.py `edited`), and nothing on the canvas said so before. Now the person reads it before
 * the first change, not afterwards in the product list. Once the model is outdated, the bar says so and names the
 * step that did it, so the effect shows where it happened. It only informs: nothing waits for an answer.
 *
 * Only with the mode switched on. A model no run built shows nothing and costs one read per change: `rev` moves
 * with every write to the model (the workbench's `modelRev`), from the canvas, the chat or an external agent. A
 * batch run publishes a model without such a write, so the bar also reads again, at most every RUN_READ_MS, while a
 * run reports steps; and removing the orchestration data in Settings tells it through `standingsChanged`.
 */
import { useEffect, useState } from 'react'
import { useAppSettings } from '../../lib/appSettings'
import { reviewApi, type ModelStanding } from './reviewApi'

/** How often a working batch run makes the bar read again: its steps come every 400 ms. */
const RUN_READ_MS = 2000

const rereaders = new Set<() => void>()

/** The orchestration data changed without a write to the open model (it was removed): the bar reads again. */
export function standingsChanged(): void {
  for (const fn of rereaders) fn()
}

/** What the bar says for each state a person can change the model in; a model being built shows no bar. */
export function standingText(s: ModelStanding): string | null {
  const where = `in portfolio “${s.portfolio.name}”`
  // A change outside a run, or one of the indicators, goes back to review without a run (returning.py).
  const back = '“Back to review” in the review queue checks it again'
  const change = `a change here marks it outdated, and ${back}.`
  if (s.state === 'accepted') return `This model is accepted ${where}: ${change}`
  if (s.state === 'needs_review') return `This model waits for review ${where}: ${change}`
  if (s.state === 'stale')
    return `This model is outdated ${where}: ${back}, unless only a new run answers what changed.`
  return null
}

export default function ModelStandingBar({
  workspace,
  database,
  rev
}: {
  /** The active workspace: a model of the same name in another one is another model, of another portfolio. */
  workspace: string
  /** The open model; null where the page shows none. */
  database: string | null
  rev: number
}): JSX.Element | null {
  const on = useAppSettings().orchestrationEnabled === true
  const asked = on && database ? `${workspace}\n${database}` : null
  // Kept with the model it answers for: after a switch, the last model's bar must not stand over the new one
  // while its own read is under way.
  const [seen, setSeen] = useState<{ asked: string; model: ModelStanding | null } | null>(null)
  const [again, setAgain] = useState(0)
  useEffect(() => {
    if (!asked) return
    const read = (): void => setAgain((n) => n + 1)
    let timer: ReturnType<typeof setTimeout> | null = null
    const off = window.prism.orchestration.onRunChanged(() => {
      timer ??= setTimeout(() => {
        timer = null
        read()
      }, RUN_READ_MS)
    })
    rereaders.add(read)
    return () => {
      off()
      if (timer) clearTimeout(timer)
      rereaders.delete(read)
    }
  }, [asked])
  useEffect(() => {
    if (!asked || !database) return
    let current = true
    reviewApi.modelStanding(database).then(
      (r) => current && setSeen({ asked, model: r.model }),
      // A failed read shows no bar rather than an error over the canvas.
      () => current && setSeen({ asked, model: null })
    )
    return () => {
      current = false
    }
    // `asked` carries the workspace too: `database` alone would miss a switch to a model of the same name.
  }, [asked, database, rev, again])
  const model = seen && seen.asked === asked ? seen.model : null
  const text = model ? standingText(model) : null
  if (!model || !text) return null
  const why = model.state === 'stale' ? model.stale_reason : null
  return (
    <div
      className={`orch-standing ${model.state}`}
      role="status"
      aria-live="polite"
      aria-label="Orchestration state of this model"
      title={model.product.name ? `Built by a batch run for the product “${model.product.name}”.` : undefined}
    >
      <span>{text}</span>
      {why ? (
        <span className="orch-standing-why" title={why}>
          {why}
        </span>
      ) : null}
    </div>
  )
}
