/**
 * Opening the model of a version as a model of its own, under a name that says where it is from. The version and the
 * model of today stay as they are.
 */
import { useState } from 'react'

import DialogBox from '../../components/DialogBox'
import EscapeCloser from '../../components/EscapeCloser'
import { reloadFolders } from '../../lib/modelFolders'
import { copyName } from './versionText'

interface Props {
  versionId: string
  versionName: string
  productId: string
  model: string
  onClose: () => void
  onOpened: (database: string) => void
}

export default function OpenCopy(p: Props): JSX.Element {
  const [name, setName] = useState(copyName(p.model, p.versionName))
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  /** One id for as long as the dialog is open: tried again after a lost answer, the copy that was made is opened. */
  const [birth] = useState(() => crypto.randomUUID())

  const open = async (): Promise<void> => {
    if (busy || !name.trim()) return
    setBusy(true)
    setError(null)
    try {
      const made = await window.prism.orchestration.openVersionCopy({
        versionId: p.versionId,
        productId: p.productId,
        name: name.trim(),
        birth
      })
      if ('error' in made) {
        setError(made.error)
        setBusy(false)
        return
      }
      void reloadFolders() // the copy is filed beside its original
      p.onOpened(made.database)
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e))
      setBusy(false)
    }
  }
  const close = (): void => {
    if (!busy) p.onClose()
  }
  return (
    <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && close()}>
      <EscapeCloser onClose={close} />
      <DialogBox className="modal confirm-modal" label="Open as a copy">
        <h3>Open as a copy</h3>
        <p className="confirm-msg">
          Makes a new model with the content and the amounts of {p.versionName}. It belongs to no product; the
          version and the model of today stay as they are.
        </p>
        <p className="confirm-msg">
          Calculated again, results can differ: the copy links to the background, methods and My processes as
          they are in this workspace now.
        </p>
        <div className="orch-version-form">
          <label>
            Name
            <input
              className="orch-input"
              autoFocus
              aria-label="Name of the copy"
              value={name}
              disabled={busy}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && void open()}
            />
          </label>
        </div>
        {error ? (
          <p className="wb-error" role="alert">
            {error}
          </p>
        ) : null}
        <div className="modal-actions">
          <button className="btn sm" disabled={busy} onClick={close}>
            Cancel
          </button>
          <button className="btn sm primary" disabled={busy || !name.trim()} onClick={() => void open()}>
            {busy ? 'Opening…' : 'Open copy'}
          </button>
        </div>
      </DialogBox>
    </div>
  )
}
