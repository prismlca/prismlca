/** The New workspace dialog: a name and, where another workspace has background data, what to copy of it. */
import { useState } from 'react'
import Modal from '../components/Modal'
import { type BackgroundChoice, useBackgroundSources } from '../lib/backgroundSources'
import BackgroundCopyFields from './BackgroundCopyFields'

export default function NewWorkspaceModal({
  onClose,
  onCreate
}: {
  onClose: () => void
  onCreate: (name: string, copy: BackgroundChoice | null) => Promise<unknown>
}): JSX.Element {
  const sources = useBackgroundSources()
  const [copy, setCopy] = useState<BackgroundChoice | null>(null)
  return (
    <Modal
      title="New workspace"
      submitLabel="Create"
      onClose={onClose}
      onSubmit={(values) => onCreate(values.name, copy)}
      incomplete={copy !== null && !copy.databases.length}
      fields={[
        {
          key: 'name',
          label: 'Workspace name (e.g. ecoinvent-3.11 for a second release)',
          value: '',
          required: true
        }
      ]}
    >
      {sources.length ? (
        <BackgroundCopyFields
          sources={sources}
          value={copy}
          onChange={setCopy}
          none="Start empty, import it afterwards"
        />
      ) : null}
    </Modal>
  )
}
