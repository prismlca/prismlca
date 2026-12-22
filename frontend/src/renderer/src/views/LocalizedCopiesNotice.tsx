/**
 * Which localized datasets an export carries. Localize copies a background dataset with its whole inventory
 * into the model, and an export writes that copy out in full; the person exporting reads here which ones,
 * and out of which database. The recognition is the backend's (`/bundle/localized`).
 */
import type React from 'react'
import { useEffect, useState } from 'react'
import { api } from '../lib/api'

interface LocalizedCopy {
  name: string
  location: string
  databases: string[]
  /** A dataset of My processes: it travels only with the library section. */
  library: boolean
}

const SHOWN = 8

export default function LocalizedCopiesNotice({
  database,
  withLibrary
}: {
  database: string
  withLibrary: boolean
}): React.JSX.Element | null {
  const [copies, setCopies] = useState<LocalizedCopy[]>([])
  const [failed, setFailed] = useState(false)

  useEffect(() => {
    let live = true
    setCopies([])
    setFailed(false)
    api<{ copies: LocalizedCopy[] }>(
      'GET',
      `/api/v1/bundle/localized?database=${encodeURIComponent(database)}`
    )
      .then((r) => live && setCopies(r.copies))
      .catch(() => live && setFailed(true))
    return () => {
      live = false
    }
  }, [database])

  if (failed) {
    return (
      <p className="settings-hint">Could not check which processes of this model are localized datasets.</p>
    )
  }
  const carried = copies.filter((c) => withLibrary || !c.library)
  if (!carried.length) return null
  const sources = [...new Set(carried.flatMap((c) => c.databases))].sort()
  const rest = carried.length - SHOWN
  return (
    <div className="settings-notice" role="note" aria-label="Localized datasets in this export">
      This export carries the inventory data of{' '}
      <strong>
        {carried.length} localized dataset{carried.length === 1 ? '' : 's'}
      </strong>{' '}
      from {sources.join(' and ')}. Send it only to someone who has the same database.
      <ul>
        {carried.slice(0, SHOWN).map((c, i) => (
          <li key={i}>
            {c.name}
            {c.location ? ` (${c.location})` : ''}
          </li>
        ))}
        {rest > 0 ? <li>and {rest} more</li> : null}
      </ul>
      Recognized by name, product and location — a copy you renamed is not listed.
    </div>
  )
}
