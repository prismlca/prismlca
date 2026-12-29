import { useState } from 'react'
import { errMsg } from '../../lib/errors'

/** The field that names a new folder. With `choices` it also asks which folder to put it in; without, the
 *  place is given (the "+" of a folder). A refusal is shown right here, under the name that was refused. */
export default function NewFolder({
  choices,
  onCreate,
  onClose
}: {
  /** The folders that can hold another one, by path. */
  choices?: Array<{ id: string; label: string }>
  /** `inside` is the chosen folder, null for none. Resolves once the folder exists. */
  onCreate: (name: string, inside: string | null) => Promise<void>
  onClose: () => void
}): JSX.Element {
  const [name, setName] = useState('')
  const [inside, setInside] = useState('')
  const [err, setErr] = useState<string | null>(null)

  const submit = (): void => {
    if (!name.trim()) return onClose()
    setErr(null)
    onCreate(name.trim(), inside || null).then(onClose, (e) => setErr(errMsg(e)))
  }

  return (
    <>
      <div className="ov-folder-new">
        <input
          autoFocus
          placeholder={choices ? 'Folder name…' : 'Subfolder name…'}
          value={name}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter') submit()
            if (e.key === 'Escape') onClose()
          }}
        />
        {choices?.length ? (
          <select aria-label="Create it in" value={inside} onChange={(e) => setInside(e.target.value)}>
            <option value="">— top level —</option>
            {choices.map((c) => (
              <option key={c.id} value={c.id}>
                {c.label}
              </option>
            ))}
          </select>
        ) : null}
        <button className="btn sm primary" onClick={submit} disabled={!name.trim()}>
          Create
        </button>
        <button className="btn sm" onClick={onClose}>
          Cancel
        </button>
      </div>
      {err ? (
        <div className="ov-folder-err" role="alert">
          {err}
        </div>
      ) : null}
    </>
  )
}
