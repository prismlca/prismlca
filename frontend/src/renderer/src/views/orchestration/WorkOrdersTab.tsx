/**
 * A portfolio's work orders: changes to many models at once. One is written as a filter (which products) and
 * a change (in words, and as a plan where it can be); a dry run shows for every target what would change,
 * from what to what, and writes nothing; Start runs exactly those targets. Afterwards each target says what
 * it came to, and a changed model can be put back from its backup.
 *
 * "Check against newer knowledge" opens the work order that checks published models against the knowledge entries
 * they have not seen (the waiting draft, or a new one) and runs its dry run: every target with its open entries.
 *
 * Edits apply as they are made; the draft is saved a moment after the last keystroke (useWorkOrderDraft).
 * Before targets go to an AI worker, Start says how many, with which model, and what the run may spend, as
 * Build models does; the buttons that ask a model for a filter or a plan say the model and about what it costs.
 */
import { useCallback, useEffect, useRef, useState } from 'react'

import { AddIcon } from '../../components/icons'
import { PROVIDER_CAPS } from '../../../../shared/providerCaps'
import { useAppSettings } from '../../lib/appSettings'
import type { ConfirmSpec } from '../ConfirmDialog'
import FilterEditor from './FilterEditor'
import OrderKnowledge from './OrderKnowledge'
import PlanEditor from './PlanEditor'
import KeptBackEntries from './KeptBackEntries'
import PrecheckBar from './PrecheckBar'
import SortingBar from './SortingBar'
import { usePrecheckRun } from './precheckRun'
import { workOrderText } from './runPreview'
import WorkTargets from './WorkTargets'
import { useProposalEstimate } from './useProposalEstimate'
import VersionReminder from './VersionReminder'
import { useWorkOrderDraft } from './useWorkOrderDraft'
import { workOrderApi, type WorkOrder, type WorkOrderRow, type WorkOrderSeed } from './workOrderApi'
import { affectedModels, OUTCOME_LABEL, verdictLabels } from './workOrderText'

const ORIGIN_LABEL: Record<WorkOrder['origin'], string> = {
  user: '',
  resync: 'product data updated',
  knowledge: 'newer knowledge'
}

const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

interface Props {
  portfolioId: string
  /** A new work order to create and open, asked for elsewhere on the page (a knowledge entry). */
  seed?: WorkOrderSeed | null
  onSeedUsed?: () => void
  onOpenRuns: () => void
  /** Show a knowledge entry on the Knowledge tab. */
  onOpenEntry: (id: string) => void
  onConfirm: (spec: ConfirmSpec) => void
}

function counts<K extends string>(c: Partial<Record<K, number>>, label: Record<K, string>): string {
  return (Object.entries(c) as Array<[K, number]>)
    .map(([k, n]) => `${n} ${label[k].toLowerCase()}`)
    .join(' · ')
}

export default function WorkOrdersTab({
  portfolioId,
  seed,
  onSeedUsed,
  onOpenRuns,
  onOpenEntry,
  onConfirm
}: Props): JSX.Element {
  const [rows, setRows] = useState<WorkOrderRow[]>([])
  const [busy, setBusy] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const list = useCallback(() => {
    workOrderApi
      .list(portfolioId)
      .then(setRows)
      .catch((e: unknown) => setError(message(e)))
  }, [portfolioId])
  const { order, draft, dirty, show, edit, flush, discard } = useWorkOrderDraft(setError, list)
  // The provider the run will use: the one Settings names when it starts (main/orchestration/scheduler.ts).
  const provider = PROVIDER_CAPS[useAppSettings().provider ?? 'openrouter']?.name
  const proposal = useProposalEstimate(portfolioId, order?.state === 'draft')

  const open = useCallback(
    (id: string) => {
      workOrderApi
        .get(id)
        .then(show)
        .catch((e: unknown) => setError(message(e)))
    },
    [show]
  )

  useEffect(list, [list])

  // A seed creates one work order, even when the effect runs twice for it.
  const seeded = useRef<WorkOrderSeed | null>(null)
  useEffect(() => {
    if (!seed || seeded.current === seed) return
    seeded.current = seed
    workOrderApi
      .create(portfolioId, seed)
      .then((o) => {
        show(o)
        list()
      })
      .catch((e: unknown) => setError(message(e)))
      .finally(() => onSeedUsed?.())
  }, [seed, portfolioId, show, list, onSeedUsed])

  // A run of the open order moved on: read it again.
  useEffect(() => {
    const off = window.prism.orchestration.onRunChanged((runId) => {
      if (order && order.runs.some((r) => r.id === runId)) open(order.id)
      list()
    })
    return () => {
      off()
    }
  }, [order, open, list])

  const act = (label: string, fn: () => Promise<void>): void => {
    setBusy(label)
    setError(null)
    fn()
      .catch((e: unknown) => setError(message(e)))
      .finally(() => setBusy(null))
  }

  const create = (): void =>
    act('create', async () => {
      show(await workOrderApi.create(portfolioId, { title: 'New work order' }))
      list()
    })

  const recheck = (): void =>
    act('recheck', async () => {
      const o = await workOrderApi.knowledgeDraft(portfolioId)
      show(o.state === 'draft' ? await workOrderApi.dryRun(o.id) : o)
      list()
    })

  const dryRun = (): void =>
    act('dry', async () => {
      const saved = await flush()
      if (saved) show(await workOrderApi.dryRun(saved.id))
    })

  /** ``affected``: first leaves out what the pre-check found nothing to change in, and takes that back unless it
   *  starts. What a person left out already is their choice: then it marks nothing. */
  const start = (follow = false, affected = false): void =>
    act('start', async () => {
      // The draft as shown is what starts: an edit still waiting is saved first, and outdates the dry run.
      const saved = await flush()
      if (!saved) return
      if (!follow && !saved.dry_run_current)
        throw new Error('The work order changed after its dry run: run the dry run again, then start it.')
      const orch = window.prism.orchestration
      const marks = affected && !saved.precheck?.left_out && !!saved.precheck?.can_leave_out
      if (marks) show(await workOrderApi.leaveOut(saved.id, true))
      const undo = async (): Promise<void> => {
        if (marks) show(await workOrderApi.leaveOut(saved.id, false))
      }
      const preview = await orch.previewWorkOrder(saved.id, follow)
      if (preview.error) {
        await undo()
        throw new Error(preview.error)
      }
      // The start names what was shown: the backend refuses it when more targets would go to an AI worker or
      // run beside it by now (a run that held a product ended in between), and the next Start shows it.
      const go = async (): Promise<void> => {
        const shown = { ai: preview.products, queued: preview.products + preview.planned }
        const r = follow
          ? await orch.followUpWorkOrder(saved.id, shown)
          : await orch.startWorkOrder(saved.id, shown)
        if (r.error) setError(r.error)
        open(saved.id)
        list()
      }
      // A run whose targets all follow the plan or end at once spends nothing: it starts without a question.
      if (!preview.products) return go()
      onConfirm({
        title: follow ? 'Run the answered targets?' : `Start “${saved.title}”?`,
        message: workOrderText(preview, provider),
        confirmLabel: follow ? 'Run the answered targets' : 'Start',
        onCancel: () => void undo().catch((e: unknown) => setError(message(e))),
        onConfirm: () => act('start', go)
      })
    })

  const cancel = (): void => {
    if (!order) return
    onConfirm({
      title: `Cancel “${order.title}”?`,
      message: 'The draft and its dry run are put away. No model is touched.',
      confirmLabel: 'Cancel work order',
      danger: true,
      onConfirm: () =>
        act('cancel', async () => {
          discard()
          await workOrderApi.cancel(order.id)
          show(null)
          list()
        })
    })
  }

  const draftState = order?.state === 'draft'
  // Its pre-check judges the dry run as it is: a new one, or the start, would throw away what it is paid for.
  const precheck = usePrecheckRun()
  const prechecking = precheck.running && precheck.orderId === order?.id
  const followUp = order?.state === 'started' && order.answered_waiting > 0
  return (
    <div className="orch-wo" role="region" aria-label="Work orders">
      <aside className="orch-wo-list" aria-label="Work order list">
        <button className="btn sm ico-label" disabled={busy !== null} onClick={create}>
          <AddIcon /> New work order
        </button>
        <button
          className="btn sm"
          disabled={busy !== null}
          onClick={recheck}
          title="Check published models against the knowledge entries they have not seen yet"
        >
          {busy === 'recheck' ? 'Checking…' : 'Check against newer knowledge'}
        </button>
        {rows.map((r) => (
          <button
            key={r.id}
            className={`orch-wo-item${order?.id === r.id ? ' on' : ''}`}
            aria-label={`Open the work order ${r.title}`}
            onClick={() => open(r.id)}
          >
            <span>{r.title}</span>
            <span className="hint-sm">
              {r.state === 'draft' ? 'draft' : (r.run_state ?? r.state)}
              {r.targets ? ` · ${r.targets} target(s)` : ''}
              {ORIGIN_LABEL[r.origin] ? ` · ${ORIGIN_LABEL[r.origin]}` : ''}
            </span>
          </button>
        ))}
        {!rows.length ? <p className="hint-sm">No work orders yet.</p> : null}
      </aside>
      <div className="orch-wo-main">
        {error ? (
          <div className="wb-error" onClick={() => setError(null)}>
            {error}
          </div>
        ) : null}
        {!order ? (
          <p className="orch-empty">
            A work order changes many models at once: choose the products with a filter, say what should
            change, look at the dry run, then start it.
          </p>
        ) : (
          <>
            <div className="orch-wo-head">
              <input
                className="orch-input wide"
                aria-label="Work order title"
                value={draft.title ?? ''}
                disabled={!draftState}
                onChange={(e) => edit({ title: e.target.value })}
              />
              {ORIGIN_LABEL[order.origin] ? (
                <span className="hint-sm">{ORIGIN_LABEL[order.origin]}</span>
              ) : null}
            </div>
            {order.family_behind ? (
              <p className="hint-sm" aria-label="Families to check">
                {order.family_behind === 1
                  ? 'One product of this portfolio with changed data has a new name or category and still the family set before.'
                  : `${order.family_behind.toLocaleString('en')} products of this portfolio with changed data have a new name or category and still the family set before.`}{' '}
                {order.family_behind === 1 ? 'Check it' : 'Check them'} on the Products tab (“New name or
                category”) before you start: the AI worker updates each model with the knowledge of its
                family. A model whose product is another kind now may be better built anew.
              </p>
            ) : null}
            <FilterEditor
              portfolioId={portfolioId}
              estimate={proposal?.filter}
              value={draft.selection ?? ''}
              disabled={!draftState}
              onChange={(text) => edit({ selection: text })}
            />
            {order.origin === 'knowledge' ? (
              <section className="orch-wo-section" aria-label="What the AI worker does">
                <h4>Change</h4>
                <p className="hint-sm">
                  Each target is a published model with knowledge entries that may concern its family and were
                  written or corrected after it was built. That does not make the model wrong: often nothing
                  has to change. The AI worker checks the model against each of them, changes it where an
                  entry holds for it, and answers every entry. The knowledge base stays as it is during the
                  run; an entry written after the start waits for the next check.
                </p>
              </section>
            ) : (
              <PlanEditor
                portfolioId={portfolioId}
                estimate={proposal?.plan}
                intent={draft.intent ?? ''}
                plan={draft.plan ?? null}
                ambiguous={draft.ambiguous ?? 'decide'}
                disabled={!draftState}
                onIntent={(text) => edit({ intent: text })}
                onPlan={(plan) => edit(plan ? { plan } : { plan: null, clear_plan: true }, true)}
                onAmbiguous={(mode) => edit({ ambiguous: mode }, true)}
              />
            )}
            <OrderKnowledge changes={order.knowledge_changes ?? []} onOpen={onOpenEntry} />
            <section className="orch-wo-section" aria-label="Dry run">
              <div className="orch-wo-row">
                <h4>Dry run</h4>
                <span className="hint-sm">
                  {order.dry_run.at
                    ? `${counts(order.counts.verdict, verdictLabels(order))}${order.dry_run.unknown ? ` · ${order.dry_run.unknown} cannot be decided (left out)` : ''}${order.precheck?.left_out ? ` · ${order.precheck.left_out.toLocaleString('en')} of them left out` : ''}`
                    : 'Shows what every target would get; writes nothing.'}
                  {order.dry_run.at && !order.dry_run_current && draftState
                    ? ' — out of date: the filter or the plan changed since.'
                    : ''}
                </span>
                <span className="spacer" />
                {draftState ? (
                  <>
                    <button className="btn sm" disabled={busy !== null || prechecking} onClick={dryRun}>
                      {busy === 'dry' ? 'Running…' : 'Dry run'}
                    </button>
                    <button
                      className={affectedModels(order) ? 'btn sm' : 'btn sm primary'}
                      disabled={
                        busy !== null ||
                        prechecking ||
                        dirty ||
                        !order.dry_run_current ||
                        !order.targets_total
                      }
                      onClick={() => start()}
                    >
                      Start
                    </button>
                    <button className="btn sm" disabled={busy !== null} onClick={cancel}>
                      Cancel
                    </button>
                  </>
                ) : (
                  <>
                    <span className="hint-sm">{counts(order.counts.outcome, OUTCOME_LABEL)}</span>
                    {followUp ? (
                      <button className="btn sm" disabled={busy !== null} onClick={() => start(true)}>
                        Run the answered targets
                      </button>
                    ) : null}
                    <button className="btn sm" onClick={onOpenRuns}>
                      Open in Runs
                    </button>
                  </>
                )}
              </div>
              {draftState && order.dry_run_current && order.targets_total ? (
                <VersionReminder portfolioId={portfolioId} />
              ) : null}
              {order.origin === 'knowledge' && draftState ? (
                <>
                  <SortingBar
                    portfolioId={portfolioId}
                    version={order.dry_run.at}
                    disabled={busy !== null || prechecking}
                    provider={provider}
                    onConfirm={onConfirm}
                    onSorted={dryRun}
                    onError={setError}
                  />
                  <KeptBackEntries
                    portfolioId={portfolioId}
                    version={order.dry_run.at}
                    disabled={busy !== null || prechecking}
                    onIncluded={dryRun}
                    onError={setError}
                  />
                </>
              ) : null}
              <PrecheckBar
                key={order.id}
                order={order}
                disabled={busy !== null || dirty}
                provider={provider}
                onConfirm={onConfirm}
                onOrder={show}
                onReload={() => open(order.id)}
                onUpdate={() => start(false, true)}
                onError={setError}
              />
              <WorkTargets
                order={order}
                onOrder={show}
                onReload={() => open(order.id)}
                onConfirm={onConfirm}
                onError={setError}
              />
            </section>
          </>
        )}
      </div>
    </div>
  )
}
