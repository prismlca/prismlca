/**
 * The model list's folders as the tree they are: who is inside whom, on which level, along which path, and
 * which models each one holds. Pure, and the one place that works this out: whoever shows folders, offers
 * them for choosing or looks one up asks here.
 *
 * The backend (engine/model_folders.py) hands out one alphabetical list in which a folder names the one
 * around it, and has already put right what a file can get wrong: every `parent` is a folder of the same
 * list, and following the parents ends at the top. How many levels there may be comes with that list.
 */

export interface TreeFolder {
  id: string
  name: string
  /** The folder around it; absent at the top. */
  parent?: string
}

export interface FolderNode<F extends TreeFolder = TreeFolder> {
  folder: F
  /** 1 at the top. */
  level: number
  around: FolderNode<F> | null
  /** In the order of the list, which is alphabetical. */
  children: FolderNode<F>[]
}

export interface FolderTree<F extends TreeFolder = TreeFolder> {
  top: FolderNode<F>[]
  /** Every folder by its id. */
  nodes: Map<string, FolderNode<F>>
}

export function folderTree<F extends TreeFolder>(folders: readonly F[]): FolderTree<F> {
  const nodes = new Map<string, FolderNode<F>>()
  for (const folder of folders) nodes.set(folder.id, { folder, level: 1, around: null, children: [] })
  const top: FolderNode<F>[] = []
  for (const node of nodes.values()) {
    node.around = nodes.get(node.folder.parent ?? '') ?? null
    ;(node.around?.children ?? top).push(node)
  }
  const descend = (node: FolderNode<F>, level: number): void => {
    node.level = level
    for (const child of node.children) descend(child, level + 1)
  }
  for (const node of top) descend(node, 1)
  return { top, nodes }
}

/** From the top folder down to this one, itself included. */
export function pathTo<F extends TreeFolder>(node: FolderNode<F> | null | undefined): FolderNode<F>[] {
  const path: FolderNode<F>[] = []
  for (let at = node ?? null; at; at = at.around) path.unshift(at)
  return path
}

/** "Packaging / Bottles". Names repeat in different folders, so a folder shown on its own needs its path. */
export const pathLabel = (node: FolderNode): string =>
  pathTo(node)
    .map((n) => n.folder.name)
    .join(' / ')

/** Every folder in reading order (each followed by its subfolders) with its path, for a field to choose from. */
export function folderChoices(tree: FolderTree): Array<{ id: string; label: string; level: number }> {
  const all = (nodes: FolderNode[]): FolderNode[] => nodes.flatMap((n) => [n, ...all(n.children)])
  return all(tree.top).map((n) => ({ id: n.folder.id, label: pathLabel(n), level: n.level }))
}

export interface Filed<M> {
  /** The models directly in a folder, in the order given. */
  directlyIn: (folderId: string) => M[]
  /** How many a folder holds, subfolders included. */
  countIn: (folderId: string) => number
  /** Those in no folder. */
  loose: M[]
}

/** Sort models into their folders, in one pass over them however many folders there are. */
export function fileModels<M extends { name: string }>(
  tree: FolderTree,
  models: readonly M[],
  of: Record<string, string>
): Filed<M> {
  const direct = new Map<string, M[]>()
  const counts = new Map<string, number>()
  const loose: M[] = []
  for (const model of models) {
    // A folder that is not in the list (deleted this moment) holds nothing: the model shows as loose.
    const node = tree.nodes.get(of[model.name] ?? '')
    if (!node) {
      loose.push(model)
      continue
    }
    const there = direct.get(node.folder.id)
    if (there) there.push(model)
    else direct.set(node.folder.id, [model])
    for (const n of pathTo(node)) counts.set(n.folder.id, (counts.get(n.folder.id) ?? 0) + 1)
  }
  return { directlyIn: (id) => direct.get(id) ?? [], countIn: (id) => counts.get(id) ?? 0, loose }
}
