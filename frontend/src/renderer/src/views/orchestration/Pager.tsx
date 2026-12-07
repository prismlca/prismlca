/**
 * The pager under a long table of the orchestration pages: which rows are shown out of how many, and the
 * buttons to the page before and after. Tables of a thousand products show one fixed-size page at a time
 * instead of growing in the window.
 */
interface Props {
  offset: number
  /** Rows on one page. */
  limit: number
  /** Rows there are under the current filter. */
  total: number
  /** What the rows are, for the buttons' names: "products", "tasks", … */
  what: string
  busy?: boolean
  onPage: (offset: number) => void
}

export default function Pager({ offset, limit, total, what, busy, onPage }: Props): JSX.Element | null {
  if (total <= limit && offset === 0) return null
  const last = Math.min(offset + limit, total)
  return (
    <div className="orch-more" role="navigation" aria-label={`Pages of ${what}`}>
      <button
        className="btn sm"
        aria-label={`Previous page of ${what}`}
        disabled={busy || offset === 0}
        onClick={() => onPage(Math.max(0, offset - limit))}
      >
        Previous
      </button>
      <span>
        {total ? `${(offset + 1).toLocaleString('en')}–${last.toLocaleString('en')}` : '0'} of{' '}
        {total.toLocaleString('en')} {what}
      </span>
      <button
        className="btn sm"
        aria-label={`Next page of ${what}`}
        disabled={busy || last >= total}
        onClick={() => onPage(offset + limit)}
      >
        Next
      </button>
    </div>
  )
}
