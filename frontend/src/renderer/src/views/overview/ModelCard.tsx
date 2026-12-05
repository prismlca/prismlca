import { CopyIcon, InfoIcon, SaveIcon, TrashIcon } from '../../components/icons'
import type { DatabaseInfo } from '../../lib/api'
import { fmtInt } from '../../lib/format'

/** What a card does with its model. Each handler gets the model's name. */
export interface ModelCardActions {
  onOpen: (name: string) => void
  onInfo: (name: string) => void
  onDuplicate: (name: string) => void
  onExport: (name: string) => void
  onDelete: (name: string) => void
  onDragStart: (name: string) => void
  onDragEnd: () => void
}

/** One model in the overview's folder list: its name, the four actions, its goal & scope and its size.
 *  A click opens it on the canvas; it is dragged onto a folder to file it there. */
export default function ModelCard({
  model,
  snippet,
  dragging,
  actions
}: {
  model: DatabaseInfo
  snippet?: string
  dragging: boolean
  actions: ModelCardActions
}): JSX.Element {
  const name = model.name
  return (
    <div
      className={`ov-model${dragging ? ' dragging' : ''}`}
      role="button"
      tabIndex={0}
      draggable
      onDragStart={(e) => {
        actions.onDragStart(name)
        e.dataTransfer.effectAllowed = 'move'
        // Some platforms refuse a drag with no payload at all.
        e.dataTransfer.setData('text/plain', name)
      }}
      onDragEnd={actions.onDragEnd}
      title="Open this model on the canvas"
      onClick={() => actions.onOpen(name)}
      onKeyDown={(e) => e.key === 'Enter' && actions.onOpen(name)}
    >
      <div className="ov-model-top">
        <div className="ov-model-name">{name}</div>
        <span className="ov-model-actions">
          <button
            className="ov-model-act"
            title="Goal & scope and study metadata of this model"
            aria-label="Model info"
            onClick={(e) => {
              e.stopPropagation()
              actions.onInfo(name)
            }}
          >
            <InfoIcon />
          </button>
          <button
            className="ov-model-act"
            title="Duplicate this model under a new name"
            aria-label="Duplicate model"
            onClick={(e) => {
              e.stopPropagation()
              actions.onDuplicate(name)
            }}
          >
            <CopyIcon />
          </button>
          <button
            className="ov-model-act"
            title="Export this model as a .prism file"
            aria-label="Export model"
            onClick={(e) => {
              e.stopPropagation()
              actions.onExport(name)
            }}
          >
            <SaveIcon />
          </button>
          <button
            className="ov-model-act danger"
            title="Delete this model"
            aria-label="Delete model"
            onClick={(e) => {
              e.stopPropagation()
              actions.onDelete(name)
            }}
          >
            <TrashIcon />
          </button>
        </span>
      </div>
      {snippet ? <div className="ov-model-snippet">{snippet}</div> : null}
      <div className="ov-model-meta">
        {fmtInt(model.node_count)} foreground {model.node_count === 1 ? 'process' : 'processes'}
      </div>
    </div>
  )
}
