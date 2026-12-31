/**
 * The product photos a list names and the app does not have yet, and the one way to fetch them: a click, then a
 * question that names every server with its number of photos. Nothing is asked for before that, and only the ticked
 * servers are. With "Product photos from the web" off, the line says so and offers no button.
 */
import { useEffect, useState } from 'react'

import { StopIcon } from '../../components/icons'
import { useAppSettings } from '../../lib/appSettings'
import ConfirmDialog from '../ConfirmDialog'
import { dismissPhotos, startPhotos, stopPhotos, usePhotoRun } from './photoRun'
import { photosOf, type PhotoOverview } from './photosApi'

interface Props {
  portfolioId: string
  /** Bumped when products change. */
  rev: number
  /** A fetch ended: an open product shows its photo. */
  onFinished: () => void
}

const photos = (n: number): string => `${n.toLocaleString('en')} ${n === 1 ? 'photo' : 'photos'}`

export default function PhotoBar({ portfolioId, rev, onFinished }: Props): JSX.Element | null {
  const on = useAppSettings().productPhotosEnabled === true
  const run = usePhotoRun()
  const mine = run.portfolioId === portfolioId
  const [found, setFound] = useState<PhotoOverview | null>(null)
  const [asking, setAsking] = useState(false)

  useEffect(() => {
    let live = true
    photosOf(portfolioId)
      .then((o) => live && setFound(o))
      .catch(() => live && setFound(null))
    return () => {
      live = false
    }
  }, [portfolioId, rev, run.finished])

  useEffect(() => {
    if (mine && run.finished) onFinished()
    // Only a fetch ending is news; the callback changes with every render of the parent.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [run.finished])

  const busy = run.running && mine
  const waiting = found?.waiting.length ?? 0
  const outcome = mine && !run.running ? run.outcome : null
  if (!found || (!waiting && !found.refused && !busy && !outcome)) return null
  return (
    <section className="orch-classify" aria-label="Product photos">
      <div className="orch-counts">
        <span>
          {waiting ? `${photos(waiting)} not fetched yet` : `${photos(found.saved)} saved`}
          {found.failed ? `, ${found.failed.toLocaleString('en')} of them failed before` : ''}
        </span>
        {found.refused ? (
          <span className="hint-sm" title="Only addresses that start with https:// are fetched.">
            {found.refused.toLocaleString('en')} without an https address
          </span>
        ) : null}
      </div>
      <span className="spacer" />
      {busy ? (
        <>
          <span className="orch-progress" role="status">
            Fetching photos… {run.progress ? `${run.progress.done} of ${run.progress.total}` : ''}
          </span>
          <button className="btn sm ico-label" onClick={stopPhotos}>
            <StopIcon /> Stop
          </button>
        </>
      ) : !waiting ? null : on ? (
        <button className="btn sm" disabled={run.running} onClick={() => setAsking(true)}>
          Fetch {photos(waiting)}…
        </button>
      ) : (
        <span className="hint-sm">
          Product photos from the web are off (Settings → General → Experimental).
        </span>
      )}
      {found.failures.length && !busy ? (
        <details className="orch-photo-failures">
          <summary>Why photos failed</summary>
          <ul>
            {found.failures.map((f) => (
              <li key={f.key}>
                <b>{f.key}</b>: {f.reason ?? 'unknown'}
              </li>
            ))}
          </ul>
        </details>
      ) : null}
      {outcome ? (
        <div className="wb-note orch-outcome" onClick={dismissPhotos}>
          {outcome}
        </div>
      ) : null}
      {asking ? (
        <FetchPhotos
          hosts={found.hosts}
          onFetch={(hosts) => void startPhotos(portfolioId, hosts)}
          onClose={() => setAsking(false)}
        />
      ) : null}
    </section>
  )
}

function FetchPhotos({
  hosts,
  onFetch,
  onClose
}: {
  hosts: PhotoOverview['hosts']
  onFetch: (hosts: string[]) => void
  onClose: () => void
}): JSX.Element {
  const [ticked, setTicked] = useState<ReadonlySet<string>>(() => new Set(hosts.map((h) => h.host)))
  const chosen = hosts.filter((h) => ticked.has(h.host))
  const total = chosen.reduce((n, h) => n + h.photos, 0)
  return (
    <ConfirmDialog
      spec={{
        title: 'Fetch product photos?',
        message:
          'PrismLCA asks each ticked server once per photo. It sees your IP address, the address of the photo ' +
          'and the PrismLCA version. The photos are saved with the portfolio, and an AI worker gets the photo of the ' +
          'product it works on. Untick a server you do not know.',
        confirmLabel: `Fetch ${photos(total)}`,
        onConfirm: () => onFetch(chosen.map((h) => h.host))
      }}
      blocked={!total}
      onClose={onClose}
    >
      <ul className="orch-photo-hosts" aria-label="Servers">
        {hosts.map((h) => (
          <li key={h.host}>
            <label>
              <input
                type="checkbox"
                aria-label={`Fetch from ${h.host}`}
                checked={ticked.has(h.host)}
                onChange={() =>
                  setTicked((cur) => {
                    const next = new Set(cur)
                    if (!next.delete(h.host)) next.add(h.host)
                    return next
                  })
                }
              />
              <b>{h.host}</b> <span className="hint-sm">{photos(h.photos)}</span>
            </label>
          </li>
        ))}
      </ul>
    </ConfirmDialog>
  )
}
