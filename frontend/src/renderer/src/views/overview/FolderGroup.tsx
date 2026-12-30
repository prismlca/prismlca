import type { CSSProperties } from 'react'
import type { Filed, FolderNode } from '../../../../shared/folderTree'
import type { DatabaseInfo } from '../../lib/api'
import FolderBand from './FolderBand'
import FolderModels from './FolderModels'
import type { ModelCardActions } from './ModelCard'
import NewFolder from './NewFolder'
import type { FolderDrag } from './useFolderDrag'

/** What every folder of the list needs to know about the list, the same for all of them. */
export interface FolderList {
  /** The models on show, sorted into their folders; during a search only the ones found. */
  filed: Filed<DatabaseInfo>
  query: string
  snippets: Record<string, string>
  maxDepth: number
  isOpen: (folderId: string) => boolean
  drag: FolderDrag
  cards: ModelCardActions
  /** The folder whose field for a new subfolder is open. */
  addingIn: string | null
  /** A move that was refused, shown under the folder it was dropped on. */
  refused: { at: string; text: string } | null
  onToggle: (node: FolderNode) => void
  onAdd: (node: FolderNode | null) => void
  onCreate: (name: string, inside: string | null) => Promise<void>
  onRename: (id: string, name: string) => Promise<void>
  onDelete: (node: FolderNode) => void
}

/** One folder of the model list: its heading and, open, its subfolders and then its own models. */
export default function FolderGroup({
  node,
  list
}: {
  node: FolderNode
  list: FolderList
}): JSX.Element | null {
  const { id, name } = node.folder
  const { filed, query, drag } = list
  const count = filed.countIn(id)
  // An empty folder still shows — it is a place to drop something, and hiding it would make the folder just
  // made look like it failed. Only a search shows nothing but what it found.
  if (query && count === 0) return null
  const expanded = list.isOpen(id)
  const models = filed.directlyIn(id)
  const children = node.children.filter((child) => !query || filed.countIn(child.folder.id))
  const adding = list.addingIn === id
  return (
    <div
      className={`ov-folder${expanded && !children.length ? ' block' : ''}${drag.over === id ? ' over' : ''}`}
      style={{ '--ov-in': node.level - 1 } as CSSProperties}
      data-drop={id}
    >
      <FolderBand
        name={name}
        count={count}
        expanded={expanded}
        dragging={drag.dragged?.kind === 'folder' && drag.dragged.id === id}
        onToggle={() => list.onToggle(node)}
        acts={{
          onRename: (next) => list.onRename(id, next),
          onDelete: () => list.onDelete(node),
          onAdd: node.level < list.maxDepth ? () => list.onAdd(node) : undefined,
          onDragStart: () => drag.start({ kind: 'folder', id }),
          onDragEnd: drag.end
        }}
      />
      {list.refused?.at === id ? (
        <div className="ov-folder-err" role="alert">
          {list.refused.text}
        </div>
      ) : null}
      {expanded ? (
        <>
          {adding ? (
            <NewFolder onCreate={(next) => list.onCreate(next, id)} onClose={() => list.onAdd(null)} />
          ) : null}
          {children.map((child) => (
            <FolderGroup key={child.folder.id} node={child} list={list} />
          ))}
          {models.length || !(children.length || adding) ? (
            <FolderModels
              under={children.length ? name : undefined}
              models={models}
              snippets={list.snippets}
              dragging={drag.dragged?.kind === 'model' ? drag.dragged.name : null}
              query={query}
              actions={list.cards}
            />
          ) : null}
        </>
      ) : null}
    </div>
  )
}
