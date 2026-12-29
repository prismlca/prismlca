/**
 * Which models the toolbar's switcher offers, and in which order: without a search the ones filed in the
 * same folder as the open model and the ones opened last, with a search the hits among all of them.
 * Pure — ModelSwitcherPanel draws it.
 */
import { folderTree, pathLabel, type FolderNode } from '../../../shared/folderTree'
import type { DatabaseInfo } from '../lib/api'
import { fuzzyMatch } from '../lib/fuzzyMatch'
import type { FolderState } from '../lib/modelFolders'

/** Rows of the same folder before "Show all": enough for a family, and "Last models" stays in view below. */
export const SIBLINGS_SHOWN = 8
/** Models opened last. */
export const RECENTS_SHOWN = 5

export interface ModelChoice {
  name: string
  /** The folder it is in; null = in none, or the folders are not read yet. */
  folder: FolderNode | null
  /** That folder's whole path, '' without one. */
  path: string
}

/** The models that can be opened: the workspace's own, without background databases and the library. The
 *  library is writable, but it is not a study: a dataset of it is edited where a search finds it. */
export function modelChoices(databases: DatabaseInfo[], folders: FolderState): ModelChoice[] {
  const models = databases.filter((d) => d.kind === 'foreground' && !d.read_only)
  // Before the folders are read nothing is known about where a model is, and nothing is claimed.
  if (folders.status !== 'ready') return models.map((m) => ({ name: m.name, folder: null, path: '' }))
  const tree = folderTree(folders.folders)
  const paths = new Map([...tree.nodes].map(([id, node]) => [id, pathLabel(node)]))
  return models.map((m) => {
    const id = folders.of[m.name] ?? ''
    return { name: m.name, folder: tree.nodes.get(id) ?? null, path: paths.get(id) ?? '' }
  })
}

export interface StartChoices {
  /** The open model's folder; null when it is in none. */
  folder: FolderNode | null
  /** The models directly in that folder, the open one first. */
  siblings: ModelChoice[]
  /** The models opened last, without the open one and without the siblings on display. */
  recents: ModelChoice[]
}

/** What stands in the list before anything is typed. `recent` = names, newest first; `allSiblings` = the
 *  folder is shown whole, not just its first `SIBLINGS_SHOWN`. */
export function startChoices(
  choices: ModelChoice[],
  active: string | null,
  recent: string[],
  allSiblings: boolean
): StartChoices {
  const open = choices.find((c) => c.name === active)
  const folder = open?.folder ?? null
  const siblings =
    open && folder
      ? [open, ...choices.filter((c) => c !== open && c.folder?.folder.id === folder.folder.id)]
      : []
  const listed = new Set((allSiblings ? siblings : siblings.slice(0, SIBLINGS_SHOWN)).map((c) => c.name))
  const byName = new Map(choices.map((c) => [c.name, c]))
  const recents = recent
    .filter((name) => name !== active && !listed.has(name))
    .flatMap((name) => byName.get(name) ?? [])
    .slice(0, RECENTS_SHOWN)
  return { folder, siblings, recents }
}

/** How well a model answers the search, 0 best; null = not at all. Every word must be found: in the name,
 *  in the path, or as letters in this order in the name. Letters in order are not looked for in the path —
 *  in a text that long almost any short word would be "found". */
function rank(choice: ModelChoice, words: string[]): number | null {
  const name = choice.name.toLowerCase()
  const path = choice.path.toLowerCase()
  if (!words.every((w) => path.includes(w) || fuzzyMatch(name, w))) return null
  if (name.startsWith(words.join(' '))) return 0
  if (words.every((w) => name.includes(w))) return 1
  return words.every((w) => name.includes(w) || path.includes(w)) ? 2 : 3
}

/** The hits for what is typed, best first and otherwise in the order given. Letters merely in order count only
 *  when nothing holds the words themselves: beside real hits they are noise. */
export function findChoices(choices: ModelChoice[], query: string): ModelChoice[] {
  const words = query.toLowerCase().split(/\s+/).filter(Boolean)
  const hits = choices.flatMap((choice) => {
    const r = rank(choice, words)
    return r === null ? [] : [{ choice, r }]
  })
  const found = hits.some((hit) => hit.r < 3) ? hits.filter((hit) => hit.r < 3) : hits
  return found.sort((a, b) => a.r - b.r).map((hit) => hit.choice)
}
