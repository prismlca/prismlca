/**
 * The delivered values in doubt of a portfolio, in the review queue: each judged here, and the whole list as a file
 * for whoever keeps the product data. A value leaves the list when a delivery brings another one.
 */
import { useEffect, useState } from 'react'

import { deliverBase64 } from '../../lib/download'
import { doubtsApi, type ListedDoubt } from './doubtsApi'
import DoubtVerdict from './DoubtVerdict'
import Pager from './Pager'

const PAGE = 50

interface Props {
  portfolioId: string
  /** Changes whenever the queue was read again: the list is, too. */
  stamp: unknown
  busy: boolean
  /** The open decision each of these doubts is judged with, by the doubt's id. */
  asked?: Record<string, string>
  /** Runs a judgement as the queue runs its actions: busy while it works, the queue loaded again after. */
  run: (fn: () => Promise<void>) => void
  onError: (e: unknown) => void
}

export default function DoubtList({
  portfolioId,
  stamp,
  busy,
  asked = {},
  run,
  onError
}: Props): JSX.Element | null {
  const [doubts, setDoubts] = useState<ListedDoubt[]>([])
  const [offset, setOffset] = useState(0)

  useEffect(() => {
    let live = true
    doubtsApi
      .list(portfolioId)
      .then((r) => live && setDoubts(r.doubts))
      .catch((e: unknown) => live && onError(e))
    return () => {
      live = false
    }
    // onError is made anew on every render of the queue; reading again for it would never end.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [portfolioId, stamp])

  if (!doubts.length) return null
  const at = offset < doubts.length ? offset : 0
  const open = doubts.some((d) => d.state !== 'right')
  const save = (format: 'xlsx' | 'csv'): void => {
    doubtsApi
      .export(portfolioId, format)
      .then((f) => deliverBase64(f.base64, f.filename, f.mime))
      .catch(onError)
  }
  return (
    <section className="orch-board-section" aria-label="Delivered values in doubt">
      <h4 className="orch-doubts-head">
        Delivered values in doubt ({doubts.length.toLocaleString('en')})
        <button
          className="btn sm"
          aria-label="Export the values to correct as XLSX"
          disabled={!open}
          onClick={() => save('xlsx')}
        >
          Export XLSX
        </button>
        <button
          className="btn sm"
          aria-label="Export the values to correct as CSV"
          disabled={!open}
          onClick={() => save('csv')}
        >
          Export CSV
        </button>
      </h4>
      <p className="hint-sm">
        Workers take these values of the product list for wrong. Nothing is corrected here: pass the file on
        to whoever keeps the product data. While a quantity is judged wrong, no result is put per kg, l or
        other unit by it, until a delivery brings another value.
      </p>
      <ul className="orch-review-list">
        {doubts.slice(at, at + PAGE).map((d) => (
          <li key={d.id} className="orch-decision">
            {asked[d.id] ? (
              <div>
                <b>{d.name ?? d.key}</b>: {d.field_words} delivered as {d.delivered}, likely {d.likely}.
                Judged with the answer to {asked[d.id]} above.
              </div>
            ) : (
              /* Keyed by the value on record, so a correction given elsewhere is not overwritten by the older text. */
              <DoubtVerdict
                key={`${d.state} ${d.right_value}`}
                doubt={d}
                verdict={d.state}
                busy={busy}
                onJudge={(verdict, right_value) => {
                  if (verdict !== d.state || right_value !== d.right_value)
                    run(() =>
                      doubtsApi.judge(portfolioId, { id: d.id, verdict, right_value }).then(() => undefined)
                    )
                }}
              />
            )}
          </li>
        ))}
      </ul>
      <Pager offset={at} limit={PAGE} total={doubts.length} what="delivered values" onPage={setOffset} />
    </section>
  )
}
