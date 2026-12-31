/**
 * The knowledge entries whose families are not sorted yet, and the button that has a model sort them. A batch run sorts
 * what its workers write by itself; what is left are entries from before, families that came later, and requests that
 * failed. It costs money, so a click first says how many entries, with which model and for about how much.
 */
import { useEffect, useRef, useState } from 'react'

import { StopIcon } from '../../components/icons'
import type { ConfirmSpec } from '../ConfirmDialog'
import { costPhrase } from './estimateText'
import { knowledgeApi } from './knowledgeApi'
import { dismissSorting, startSorting, stopSorting, useSortingRun } from './sortingRun'

interface Props {
  portfolioId: string
  /** Something else that must not run beside it. */
  disabled?: boolean
  /** Changes when entries or families may have. */
  version?: unknown
  provider: string | undefined
  onConfirm: (spec: ConfirmSpec) => void
  /** Entries were sorted: what depends on them is to be read again. */
  onSorted: () => void
  onError: (message: string) => void
}

const entries = (n: number): string =>
  n === 1 ? '1 knowledge entry' : `${n.toLocaleString('en')} knowledge entries`
const message = (e: unknown): string => (e instanceof Error ? e.message : String(e))

export default function SortingBar(props: Props): JSX.Element | null {
  const { portfolioId, disabled, version, provider, onConfirm, onSorted, onError } = props
  const run = useSortingRun()
  const [open, setOpen] = useState(0)
  const [asking, setAsking] = useState(false)
  const mine = run.portfolioId === portfolioId
  const busy = run.running && mine

  useEffect(() => {
    let current = true
    knowledgeApi
      .unsorted(portfolioId)
      .then((n) => current && setOpen(n))
      .catch(() => undefined)
    return () => {
      current = false
    }
  }, [portfolioId, version, busy])

  const was = useRef(busy)
  useEffect(() => {
    if (was.current && !busy) onSorted()
    was.current = busy
    // Only its end is news; the callback changes with every render of the parent.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [busy])

  const outcome = mine && !busy ? run.outcome : null
  if (!open && !busy && !outcome) return null

  const ask = (): void => {
    setAsking(true)
    window.prism.orchestration
      .estimateSorting(portfolioId)
      .then((e) => {
        if (e.error) return onError(e.error)
        const cost = costPhrase(e.usd)
        onConfirm({
          title: `Sort ${entries(e.entries)} by family with AI?`,
          message:
            `${e.modelLabel} reads each entry and says which product families it can concern. ` +
            `${cost ? `It costs ${cost}` : 'Its price is not known here'}` +
            `${provider ? `; ${provider} bills you for it` : ''}. It stops at the cost limit for one run ` +
            '(Settings → AI → Limits). A family left out is no longer shown the entry, and its finished models are ' +
            'not checked against it; you can change that in the entry.',
          confirmLabel: 'Sort',
          onConfirm: () => void startSorting(portfolioId)
        })
      })
      .catch((e: unknown) => onError(message(e)))
      .finally(() => setAsking(false))
  }

  return (
    <div className="orch-wo-row" role="group" aria-label="Sort knowledge by family">
      {open ? (
        <span className="hint-sm">
          {entries(open)} {open === 1 ? 'is' : 'are'} not sorted by family yet: until then{' '}
          {open === 1 ? 'it counts' : 'they count'} as concerning every family still open.
        </span>
      ) : null}
      <span className="spacer" />
      {busy ? (
        <>
          <span className="orch-progress" role="status">
            Sorting… {run.progress ? `${run.progress.done} of ${run.progress.total}` : ''}
          </span>
          <button className="btn sm ico-label" aria-label="Stop sorting" onClick={stopSorting}>
            <StopIcon /> Stop
          </button>
        </>
      ) : open ? (
        <button
          className="btn sm"
          disabled={disabled || asking || run.running}
          title="Says first how many entries it asks about and what that costs"
          onClick={ask}
        >
          {asking ? 'Estimating…' : 'Sort by family with AI…'}
        </button>
      ) : null}
      {outcome ? (
        <div className="wb-note orch-outcome" onClick={dismissSorting}>
          {outcome}
        </div>
      ) : null}
    </div>
  )
}
