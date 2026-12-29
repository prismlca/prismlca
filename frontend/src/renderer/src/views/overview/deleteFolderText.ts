import type { FolderNode, FolderTree } from '../../../../shared/folderTree'

const counted = (n: number, one: string): string => (n === 1 ? one : `${n} ${one}s`)

/** What the question before deleting a folder says: that nothing in it is lost, and where it goes. `models`
 *  counts the ones directly in the folder; those in its subfolders stay where they are. */
export function deleteFolderText(tree: FolderTree, node: FolderNode, models: number): string {
  const { name } = node.folder
  const subfolders = node.children.length
  if (!models && !subfolders) return `Delete the empty folder “${name}”?`

  const lines: string[] = []
  const has = (n: number): string => (n === 1 ? 'is' : 'are')
  if (node.around) {
    const what = [
      subfolders ? counted(subfolders, 'subfolder') : '',
      models ? counted(models, 'model') : ''
    ].filter(Boolean)
    lines.push(
      `The ${what.join(' and the ')} in it ${has(models + subfolders)} kept and moved up into “${node.around.folder.name}”.`
    )
  } else {
    if (models) lines.push(`The ${counted(models, 'model')} in it ${has(models)} kept — back to Unsorted.`)
    if (subfolders)
      lines.push(
        `The ${counted(subfolders, 'subfolder')} ${has(subfolders)} kept with everything in ${subfolders === 1 ? 'it' : 'them'} and moved to the top level.`
      )
  }

  const beside = new Set(
    (node.around?.children ?? tree.top).filter((n) => n !== node).map((n) => n.folder.name.toLowerCase())
  )
  if (node.children.some((c) => beside.has(c.folder.name.toLowerCase())))
    lines.push('A subfolder whose name is already taken there gets a number added to it.')
  return `Delete the folder “${name}”?\n\n${lines.join(' ')}`
}
