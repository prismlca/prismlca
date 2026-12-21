/**
 * The review queue of a portfolio: what asks for a person, most urgent first — pilots waiting for their
 * release, decisions several products wait for, red models (and those the checks gave up on), models the
 * worker trusted that the signals do not, models off their references, a fixed sample of the green and
 * yellow ones, the other yellow ones, deferred and outdated products, each group a page at a time; first the
 * models given back to review without a run, which "accept all green" leaves out. Models are accepted one at a
 * time, as a selection, or all green ones at once (in steps, with the count so far); each is accepted only if it
 * still is what was published. Outdated ones go back to review without a run where that is enough
 * (backToReview.ts).
 */
import { useCallback, useEffect, useState } from 'react'

import ConfirmDialog, { type ConfirmSpec } from '../ConfirmDialog'
import { acceptText } from './acceptText'
import { backActions } from './backToReview'
import DecisionGroup from './DecisionGroup'
import Pager from './Pager'
import ReviewItem from './ReviewItem'
import {
  GROUP_PAGE,
  methodName,
  reviewApi,
  type QueueGroup,
  type ReviewItem as ReviewItemData,
  type ReviewQueue as Queue
} from './reviewApi'
import ThresholdsLine from './ThresholdsLine'
import { useQueuePages } from './useQueuePages'
import { useRunReload } from './useRunReload'

const GROUPS: Array<{ key: QueueGroup; title: string; hint: string }> = [
  {
    key: 'back',
    title: 'Back without a run',
    hint:
      'Calculated again as they are: only their indicators changed, or someone edited them outside a run. ' +
      'Look at each before you accept it; “Accept all green” leaves them out.'
  },
  { key: 'red', title: 'Needs a look', hint: 'Red models, and products the checks gave up on.' },
  {
    key: 'odd',
    title: 'Confident but odd',
    hint: 'The worker trusted these models; the signals put them high all the same.'
  },
  {
    key: 'references',
    title: 'Off their references',
    hint: 'Models off their anchor, supplier value or literature range, furthest first.'
  },
  {
    key: 'sample',
    title: 'Sample',
    hint: 'A fixed draw from each family’s green and yellow models, and green ones the worker doubted.'
  },
  { key: 'yellow', title: 'Other yellow models', hint: 'Weightiest first.' },
  { key: 'deferred', title: 'Deferred', hint: 'The worker found no responsible way to model these yet.' },
  {
    key: 'stale',
    title: 'Outdated',
    hint:
      'Something changed after they were built. Where only their indicators changed, or someone edited them ' +
      'outside a run, “Back to review” calculates them again without a run. Changed product data has its work ' +
      'order, “Product data updated”; a new run rebuilds the others.'
  }
]

interface Props {
  portfolioId: string
  onGoToChat: (database: string, chatId: string) => void
  onOpenRuns: () => void
  /** The queue was read or changed: the page updates the tab's count. */
  onCount?: (n: number) => void
}

/** Every outdated model is listed and each needs a run to come back: "Back to review…" would only say so. */
const onlyRunsBringBack = (shown: ReviewItemData[], count: number): boolean =>
  shown.length === count && shown.every((e) => !!e.needs_run?.length)

/** What the tab's count says: models waiting for review, decisions to answer, pilots to release. */
export const queueCount = (q: Queue): number => q.counts.waiting + q.counts.decisions + q.counts.pilots

export default function ReviewQueue({ portfolioId, onGoToChat, onOpenRuns, onCount }: Props): JSX.Element {
  const [q, setQ] = useState<Queue | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)
  const [picked, setPicked] = useState<Set<string>>(new Set())
  const [outcome, setOutcome] = useState<string[] | null>(null)
  const [confirm, setConfirm] = useState<ConfirmSpec | null>(null)
  const [progress, setProgress] = useState<string | null>(null)

  const fail = (e: unknown): void => setError(e instanceof Error ? e.message : String(e))
  const { pages, page, clear, reread } = useQueuePages(portfolioId, fail)

  /** `following` a run: the pages a person is on stay where they are. */
  const load = useCallback(
    async (following = false): Promise<void> => {
      try {
        const next = await reviewApi.queue(portfolioId)
        setQ(next)
        if (following) reread(next)
        else clear()
        onCount?.(queueCount(next))
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e))
      }
    },
    [portfolioId, onCount, reread, clear]
  )

  useEffect(() => {
    void load()
  }, [load])
  useRunReload(useCallback(() => void load(true), [load]))

  const run = (fn: () => Promise<void>): void => {
    setBusy(true)
    setError(null)
    void fn()
      .catch(fail)
      .finally(() => {
        setBusy(false)
        void load()
      })
  }

  const accept = (ids: string[], onlyGreen = false): void =>
    run(async () => {
      try {
        const res = await reviewApi.accept(portfolioId, ids, onlyGreen, (done, total) =>
          setProgress(
            total > 1
              ? `Accepting… ${done.toLocaleString('en')} of ${total.toLocaleString('en')} checked`
              : null
          )
        )
        setPicked(new Set())
        setOutcome(acceptText(res.results, res.accepted))
      } finally {
        setProgress(null)
      }
    })

  const back = backActions({ portfolioId, run, confirm: setConfirm, say: setOutcome })

  const askAcceptGreen = (): void => {
    if (!q) return
    const n = q.green_waiting.length
    const one = n === 1
    setConfirm({
      title: one ? 'Accept the one green model?' : `Accept all ${n.toLocaleString('en')} green models?`,
      message:
        `${one ? 'It is' : 'Each is'} checked first: a model that changed since it was published, or is no ` +
        'longer green, is not accepted and you are told why. The acceptance is recorded as “accept all green”.',
      confirmLabel: one ? 'Accept' : `Accept ${n.toLocaleString('en')}`,
      onConfirm: () => accept(q.green_waiting, true)
    })
  }

  if (!q)
    return (
      <div className="orch-review">
        {error ? <p className="empty">{error}</p> : <p className="empty">Loading…</p>}
      </div>
    )

  const nothing = queueCount(q) === 0 && GROUPS.every((g) => !q.counts[g.key])

  return (
    <div className="orch-review" role="region" aria-label="Review queue">
      <ThresholdsLine
        thresholds={q.thresholds}
        lead={methodName(q.lead)}
        busy={busy}
        onChange={(t) => run(() => reviewApi.setThresholds(portfolioId, t).then(() => undefined))}
      />
      {error ? (
        <div className="wb-error" onClick={() => setError(null)}>
          {error}
        </div>
      ) : null}
      <div className="orch-review-bar">
        <span>
          {q.counts.waiting} model{q.counts.waiting === 1 ? '' : 's'} wait{q.counts.waiting === 1 ? 's' : ''}{' '}
          for review
          {q.counts.green ? ` · ${q.counts.green} green` : ''}
        </span>
        <span className="spacer" />
        {picked.size ? (
          <button className="btn sm" disabled={busy} onClick={() => accept([...picked])}>
            Accept selected ({picked.size})
          </button>
        ) : null}
        <button
          className="btn sm primary"
          disabled={busy || !q.green_waiting.length}
          onClick={askAcceptGreen}
        >
          Accept all green ({q.green_waiting.length})
        </button>
      </div>
      {progress ? (
        <div className="wb-note orch-outcome" role="status">
          {progress}
        </div>
      ) : null}
      {outcome ? (
        <div className="wb-note orch-outcome" onClick={() => setOutcome(null)}>
          {outcome.map((line, i) => (
            <div key={i}>{line}</div>
          ))}
        </div>
      ) : null}

      {nothing ? <p className="empty">Nothing waits for review.</p> : null}

      {q.pilots.length ? (
        <section className="orch-board-section" aria-label="Pilots to release">
          <h4>Pilots wait for their release</h4>
          {q.pilots.map((p) => (
            <p key={p.run_id} className="hint-sm">
              {p.title}{' '}
              <button className="link-btn" onClick={onOpenRuns}>
                Review the pilots
              </button>
            </p>
          ))}
        </section>
      ) : null}

      {q.decisions.length ? (
        <section className="orch-board-section" aria-label="Decisions">
          <h4>Decisions ({q.decisions.length})</h4>
          <p className="hint-sm">
            One answer settles every product that waits for it; their run goes on when you resume it.
          </p>
          <ul className="orch-decisions">
            {q.decisions.map((g) => (
              <DecisionGroup
                key={g.group_id}
                group={g}
                busy={busy}
                onAnswer={(id, text, save) =>
                  run(async () => {
                    const res = await reviewApi.answer(portfolioId, id, text, save)
                    setOutcome([
                      `${id} answered for ${res.answered.length} product${res.answered.length === 1 ? '' : 's'}` +
                        (res.knowledge ? `, saved as ${res.knowledge.id}.` : '.')
                    ])
                  })
                }
              />
            ))}
          </ul>
        </section>
      ) : null}

      {GROUPS.filter((g) => q.counts[g.key]).map((g) => (
        <section key={g.key} className="orch-board-section" aria-label={g.title}>
          <h4>
            {g.title} ({q.counts[g.key].toLocaleString('en')})
            {g.key === 'stale' && !onlyRunsBringBack(q.groups.stale, q.counts.stale) ? (
              <button
                className="btn sm"
                aria-label="Send outdated models back to review"
                disabled={busy}
                onClick={back.askAll}
              >
                Back to review…
              </button>
            ) : null}
          </h4>
          <p className="hint-sm">{g.hint}</p>
          <ul className="orch-review-list">
            {(pages[g.key]?.items ?? q.groups[g.key]).map((item) => (
              <ReviewItem
                key={`${g.key}-${item.product_id}`}
                item={item}
                busy={busy}
                onOpen={onGoToChat}
                onAccept={(id) => accept([id])}
                onBack={g.key === 'stale' ? back.one : undefined}
                checked={!!item.binding_id && picked.has(item.binding_id)}
                onCheck={(on) =>
                  setPicked((cur) => {
                    const next = new Set(cur)
                    if (on) next.add(item.binding_id!)
                    else next.delete(item.binding_id!)
                    return next
                  })
                }
              />
            ))}
          </ul>
          <Pager
            offset={pages[g.key]?.offset ?? 0}
            limit={GROUP_PAGE}
            total={q.counts[g.key]}
            what={g.title.toLowerCase()}
            busy={busy}
            onPage={(at) => page(g.key, at)}
          />
        </section>
      ))}
      {confirm ? <ConfirmDialog spec={confirm} onClose={() => setConfirm(null)} /> : null}
    </div>
  )
}
