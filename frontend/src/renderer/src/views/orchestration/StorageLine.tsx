/**
 * What the orchestration data of the workspace takes on disk — its database, the backups work orders take
 * before they change a model, and the imported product lists — and the button that frees what the keeping
 * rules let go: backups older than 30 days that are not their model's newest, originals of older deliveries,
 * uploads that were never imported. A backup of a run that has not ended is never freed, so it works during a run.
 * And how the data moves with its workspace: it lives in the workspace folder, so a workspace backup carries it
 * whole — portfolios, runs, what was accepted — to another computer of the same person; the mode's switch and the
 * provider keys are the app's, so they do not travel.
 */
import { useCallback, useEffect, useState } from 'react'

import { orch, type StorageSummary } from './api'

export const mb = (bytes: number): string =>
  bytes < 1024 * 1024
    ? `${Math.max(1, Math.round(bytes / 1024))} KB`
    : `${(bytes / 1024 / 1024).toFixed(1)} MB`

export default function StorageLine(): JSX.Element | null {
  const [s, setS] = useState<StorageSummary | null>(null)
  const [note, setNote] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  const load = useCallback(() => {
    void orch
      .storage()
      .then(setS)
      .catch(() => setS(null))
  }, [])
  useEffect(load, [load])

  if (!s?.exists) return null
  const free = (): void => {
    setBusy(true)
    void orch
      .freeStorage()
      .then((r) =>
        setNote(r.bytes ? `Freed ${mb(r.bytes)}.` : 'Nothing could be freed: every file is still kept.')
      )
      .catch((e: unknown) => setNote(e instanceof Error ? e.message : String(e)))
      .finally(() => {
        setBusy(false)
        load()
      })
  }
  return (
    <>
      <div className="settings-field">
        <span>
          Orchestration data: {mb(s.total_bytes)} (backups {mb(s.backups.bytes)}, product lists{' '}
          {mb(s.sources.bytes)}
          {s.photos?.count ? `, product photos ${mb(s.photos.bytes)}` : ''}, records {mb(s.database.bytes)}
          {s.versions.count ? `, of which versions ${mb(s.versions.bytes)}` : ''})
        </span>
        <button className="btn sm" disabled={busy || !s.free.bytes} onClick={free}>
          {s.free.bytes ? `Free ${mb(s.free.bytes)}` : 'Nothing to free'}
        </button>
      </div>
      <p className="settings-hint">
        Backups are kept {s.rules.backup_days} days, and each model’s newest for as long as it is the newest;
        of each product list the files of its last {s.rules.originals_per_source} deliveries.
        {s.versions.count ? ' Saved versions stay until you delete them on the Versions tab.' : ''}
        {note ? ` ${note}` : ''}
      </p>
      <p className="settings-hint">
        All of it belongs to this workspace: to move its portfolios to another computer of yours, back up the
        workspace in the workspace box at the foot of the navigation and restore the backup there. Then switch
        Orchestration mode on there and enter the AI provider keys: both stay with each computer.
      </p>
    </>
  )
}
