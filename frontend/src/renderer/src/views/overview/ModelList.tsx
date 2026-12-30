/**
 * The Overview's model list: the workspace's models in their folders, folders inside folders, Unsorted at
 * the end, and the field for a new folder under them. What the list can do with its folders lives here;
 * what happens to a model is the page's (`cards`).
 */
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import { fileModels, folderChoices, folderTree, pathTo, type FolderNode } from '../../../../shared/folderTree'
import { FolderPlusIcon } from '../../components/icons'
import type { DatabaseInfo } from '../../lib/api'
import { errMsg } from '../../lib/errors'
import {
  assignFolder,
  createFolder,
  deleteFolder,
  getFolders,
  moveFolder,
  reloadFolders,
  renameFolder,
  subscribeFolders
} from '../../lib/modelFolders'
import type { ConfirmSpec } from '../ConfirmDialog'
import { deleteFolderText } from './deleteFolderText'
import FolderBand from './FolderBand'
import FolderGroup, { type FolderList } from './FolderGroup'
import FolderModels from './FolderModels'
import FoldersPending from './FoldersPending'
import { fuzzyMatch } from '../../lib/fuzzyMatch'
import type { ModelCardActions } from './ModelCard'
import NewFolder from './NewFolder'
import { OUTSIDE, useFolderDrag, type Dragged } from './useFolderDrag'

/** The Unsorted group's id among the open ones. No folder can carry it: folder ids come from the backend. */
const UNSORTED_ID = '__unsorted'

/**
 * The folders the person has open **in this run of the app**: one path, from a top folder down.
 *
 * Deliberately not persisted. Every folder starts shut; opening one is a thing you do while you are looking
 * for something. Module scope rather than component state, because the Overview unmounts whenever you go to
 * the canvas and back — the folder you just opened would close behind you every time you look at a model.
 */
let openThisSession: string[] = []

const idsTo = (node: FolderNode | null | undefined): string[] => pathTo(node).map((n) => n.folder.id)

export default function ModelList({
  models,
  query,
  snippets,
  cards,
  ask
}: {
  models: DatabaseInfo[]
  /** What is typed into "Find a model…". */
  query: string
  /** Goal and scope by model. */
  snippets: Record<string, string>
  cards: Omit<ModelCardActions, 'onDragStart' | 'onDragEnd'>
  /** Puts a question to the person first. */
  ask: (question: ConfirmSpec) => void
}): JSX.Element {
  const { folders, of, maxDepth, status } = useSyncExternalStore(subscribeFolders, getFolders)
  const names = JSON.stringify(models.map((m) => m.name))
  useEffect(() => {
    void reloadFolders()
  }, [names])

  const shown = query ? models.filter((m) => fuzzyMatch(m.name, query)) : models
  const tree = useMemo(() => folderTree(folders), [folders])
  const filed = fileModels(tree, shown, of)

  // An accordion on every level, like the Report rail's groups: opening a folder closes the ones beside it,
  // and clicking an open one closes it, so all-shut stays reachable.
  const [open, setOpenState] = useState(openThisSession)
  const setOpen = (path: string[]): void => {
    openThisSession = path
    setOpenState(path)
  }
  const toggle = (path: string[]): void => {
    setRefused(null)
    setOpen(open.includes(path[path.length - 1]) ? path.slice(0, -1) : path)
  }

  /** The folder whose field for a new one is open; `OUTSIDE` is the one under the list. */
  const [addingIn, setAddingIn] = useState<string | null>(null)
  const [refused, setRefused] = useState<FolderList['refused']>(null)

  /** Under the folder it was dropped on, or the innermost one around it that is still on show: a folder that
   *  opened under the pointer has closed again by now. */
  const refuse = (target: string, e: unknown): void => {
    const path = idsTo(tree.nodes.get(target))
    const shut = path.findIndex((id) => !query && !open.includes(id))
    setRefused({ at: (shut < 0 ? path.at(-1) : path[shut]) ?? OUTSIDE, text: errMsg(e) })
  }

  /** Whether the target takes it is the backend's to say; dropping something where it is asks nothing. */
  const place = (what: Dragged, target: string): void => {
    setRefused(null)
    const at = what.kind === 'model' ? of[what.name] : tree.nodes.get(what.id)?.folder.parent
    if ((at ?? OUTSIDE) === target) return
    const moved =
      what.kind === 'model' ? assignFolder(what.name, target || null) : moveFolder(what.id, target || null)
    void moved.catch((e) => refuse(target, e))
  }

  const listRef = useRef<HTMLDivElement | null>(null)
  const drag = useFolderDrag(listRef, place)
  const dragged = drag.dragged
  /** A folder inside another is in the air: the foot of the list offers the top level. */
  const leaving = dragged?.kind === 'folder' && !!tree.nodes.get(dragged.id)?.around
  const cardActions: ModelCardActions = {
    ...cards,
    onDragStart: (name) => drag.start({ kind: 'model', name }),
    onDragEnd: drag.end
  }

  // A search opens everything it found something in, and hides the rest.
  const isOpen = (id: string): boolean => !!query || open.includes(id) || drag.sprung.includes(id)

  const list: FolderList = {
    filed,
    query,
    snippets,
    maxDepth,
    isOpen,
    drag,
    cards: cardActions,
    addingIn,
    refused,
    onToggle: (node) => toggle(idsTo(node)),
    onAdd: (node) => {
      setAddingIn(node?.folder.id ?? null)
      if (node) setOpen(idsTo(node)) // the field is inside it
    },
    onCreate: async (name, inside) => {
      await createFolder(name, inside)
      // Shown where it was made: in a shut folder it would look like it failed.
      if (inside) setOpen(idsTo(tree.nodes.get(inside)))
    },
    onRename: renameFolder,
    onDelete: (node) => {
      const { id } = node.folder
      ask({
        title: 'Delete this folder?',
        // Counted from the assignments, not from what a search left on show.
        message: deleteFolderText(tree, node, models.filter((m) => of[m.name] === id).length),
        confirmLabel: 'Delete folder',
        danger: true,
        onConfirm: () => {
          setRefused(null)
          void deleteFolder(id).catch((e) => refuse(id, e))
        }
      })
    }
  }

  return (
    <div className="panel-b" ref={listRef} {...drag.list}>
      {models.length === 0 ? <div className="ov-empty">No models yet.</div> : null}
      {models.length > 0 && shown.length === 0 ? (
        <div className="ov-empty">No model matches “{query}”.</div>
      ) : null}
      {/* No groups at all until the folders are known (FoldersPending). */}
      {status !== 'ready' ? (
        <FoldersPending status={status} onRetry={() => void reloadFolders()} />
      ) : (
        <>
          {tree.top.map((node) => (
            <FolderGroup key={node.folder.id} node={node} list={list} />
          ))}
          {/* Always last, and there even when empty: it is where a model is dropped to leave its folder. */}
          {query && filed.loose.length === 0 ? null : (
            <div
              className={`ov-folder loose${isOpen(UNSORTED_ID) ? ' block' : ''}${dragged?.kind === 'model' && drag.over === OUTSIDE ? ' over' : ''}`}
              data-drop={OUTSIDE}
            >
              <FolderBand
                name="Unsorted"
                count={filed.loose.length}
                expanded={isOpen(UNSORTED_ID)}
                onToggle={() => toggle([UNSORTED_ID])}
              />
              {isOpen(UNSORTED_ID) ? (
                <FolderModels
                  models={filed.loose}
                  snippets={snippets}
                  dragging={dragged?.kind === 'model' ? dragged.name : null}
                  query={query}
                  actions={cardActions}
                />
              ) : null}
            </div>
          )}
        </>
      )}
      {/* Under the folders, not above them: the button that makes a folder belongs where the thing it
          makes will be. */}
      <footer className={`ov-folder-end${leaving ? ' leaving' : ''}${drag.over === OUTSIDE ? ' over' : ''}`}>
        {addingIn === OUTSIDE ? (
          <NewFolder
            choices={folderChoices(tree).filter((c) => c.level < maxDepth)}
            onCreate={list.onCreate}
            onClose={() => setAddingIn(null)}
          />
        ) : (
          <button
            className="btn ico-label ov-newfolder"
            onClick={() => setAddingIn(OUTSIDE)}
            title="New folder — group the models by what they are for"
          >
            <FolderPlusIcon /> {leaving ? 'Drop here: top level' : 'Folder'}
          </button>
        )}
        {refused?.at === OUTSIDE ? (
          <div className="ov-folder-err" role="alert">
            {refused.text}
          </div>
        ) : null}
      </footer>
    </div>
  )
}
