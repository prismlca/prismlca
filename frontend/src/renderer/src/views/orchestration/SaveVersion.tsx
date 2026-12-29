/**
 * Saving a version, or changing the name and note of one that is saved. Saving reads every model of the portfolio, so
 * it says how far it is; until it ends nothing in the workspace can be changed.
 */
import { useEffect, useState } from 'react'

import DialogBox from '../../components/DialogBox'
import EscapeCloser from '../../components/EscapeCloser'
import { versionsApi, type VersionList, type VersionRow } from './versionsApi'
import { nextName } from './versionText'

interface Props {
  portfolioId: string
  list: VersionList
  /** The saved version to rename; none to save a new one. */
  version?: VersionRow
  onClose: () => void
  onSaved: (saved: VersionRow, notice: string | null) => void
}

const many = (n: number, one: string): string => `${n.toLocaleString('en')} ${one}${n === 1 ? '' : 's'}`

export default function SaveVersion({ portfolioId, list, version, onClose, onSaved }: Props): JSX.Element {
  const [name, setName] = useState(version?.name ?? nextName(list.versions.map((v) => v.name)))
  const [note, setNote] = useState(version?.note ?? '')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [read, setRead] = useState<{ done: number; total: number } | null>(null)

  useEffect(() => {
    if (!busy || version) return
    const timer = setInterval(
      () =>
        void versionsApi
          .progress()
          .then((p) => p.saving && p.total && setRead(p))
          .catch(() => undefined),
      500
    )
    return () => clearInterval(timer)
  }, [busy, version])

  const save = (): void => {
    if (busy || !name.trim()) return
    setBusy(true)
    setError(null)
    const done = version
      ? versionsApi.edit(version.id, name, note).then((v) => onSaved(v, null))
      : versionsApi
          .save(portfolioId, name, note)
          .then((v) =>
            onSaved(
              v,
              v.unreadable.length
                ? `Saved “${v.name}” without the content of ${many(v.unreadable.length, 'model')} that could not be read: ${v.unreadable.join(', ')}.`
                : `Saved “${v.name}”.`
            )
          )
    done.catch((e: unknown) => {
      setError(e instanceof Error ? e.message : String(e))
      setBusy(false)
    })
  }
  const close = (): void => {
    if (!busy) onClose()
  }
  const title = version ? 'Rename version' : 'Save version'
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && close()}>
      <EscapeCloser onClose={close} />
      <DialogBox className="modal confirm-modal" label={title}>
        <h3>{title}</h3>
        {version ? null : (
          <p className="confirm-msg">
            Keeps the portfolio as it is now: every product with its data and results, and the content of its{' '}
            {many(list.models, 'finished model')}. You can look at it and compare it later, whatever changes
            here. Sales figures and private columns are not part of it.
          </p>
        )}
        <div className="orch-version-form">
          <label>
            Name
            <input
              className="orch-input"
              autoFocus
              aria-label="Version name"
              value={name}
              maxLength={80}
              disabled={busy}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && save()}
            />
          </label>
          <label>
            Note
            <textarea
              className="orch-input"
              aria-label="Version note"
              placeholder="What it stands for, if you like"
              rows={2}
              value={note}
              maxLength={1000}
              disabled={busy}
              onChange={(e) => setNote(e.target.value)}
            />
          </label>
        </div>
        {busy && !version ? (
          <p className="hint-sm" role="status">
            {read
              ? `Reading the models: ${read.done.toLocaleString('en')} of ${read.total.toLocaleString('en')}…`
              : 'Reading the models…'}{' '}
            Until it is saved, nothing in this workspace can be changed.
          </p>
        ) : null}
        {error ? <p className="wb-error">{error}</p> : null}
        <div className="modal-actions">
          <button className="btn sm" disabled={busy} onClick={close}>
            Cancel
          </button>
          <button className="btn sm primary" disabled={busy || !name.trim()} onClick={save}>
            {version ? 'Rename' : busy ? 'Saving…' : 'Save version'}
          </button>
        </div>
      </DialogBox>
    </div>
  )
}
