/** The words around sorting a portfolio's models into folders (SortIntoFolders.tsx). */
import type { ConfirmSpec } from '../ConfirmDialog'
import type { FolderSorting } from './api'

const count = (n: number, one: string, many = `${one}s`): string =>
  `${n.toLocaleString('en')} ${n === 1 ? one : many}`

/** What stays outside the portfolio's folder, as a sentence of its own; empty when nothing does. */
const elsewhere = (p: FolderSorting): string =>
  p.elsewhere
    ? ` ${count(p.elsewhere, 'model')} you moved to other folders ${p.elsewhere === 1 ? 'stays' : 'stay'} there.`
    : ''

/** Why there is nothing to ask; null when there is something to do. */
export function nothingToSort(p: FolderSorting): string | null {
  if (p.moved || p.made || p.put_back || p.renamed || p.removed) return null
  if (!p.models) return 'There are no models to sort yet: Build models creates them.'
  if (p.elsewhere === p.models)
    return 'Nothing to sort: all models of this portfolio are in folders you moved them to.'
  return `Nothing to sort: the models are in “${p.folder}” as the tree has them.${elsewhere(p)}`
}

/** The changes to the folders themselves: "makes 12 folders, renames 1 and removes 2 empty ones". */
function folderChanges(p: FolderSorting): string {
  const parts = [
    p.made ? `makes ${count(p.made, 'folder')}` : '',
    p.put_back ? `puts ${count(p.put_back, 'folder')} back in place` : '',
    p.renamed ? `renames ${count(p.renamed, 'folder')} after the tree` : '',
    p.removed ? `removes ${count(p.removed, 'empty folder')}` : ''
  ].filter(Boolean)
  if (!parts.length) return ''
  const last = parts.pop()
  return ` This ${parts.length ? `${parts.join(', ')} and ${last}` : last}.`
}

export function sortQuestion(p: FolderSorting): Omit<ConfirmSpec, 'onConfirm'> {
  return {
    title: p.moved ? `Sort ${count(p.moved, 'model')} into folders?` : 'Bring the folders up to date?',
    message:
      (p.moved
        ? `On the Overview, ${p.moved === 1 ? 'it goes' : 'they go'} into “${p.folder}”, in subfolders that follow the product tree.`
        : `Every model is in its folder already; the folders in “${p.folder}” on the Overview are not as the tree has them.`) +
      folderChanges(p) +
      (p.moved && p.higher
        ? ` ${count(p.higher, 'model')} ${p.higher === 1 ? 'is' : 'are'} placed deeper in the tree than folders go and ${p.higher === 1 ? 'goes' : 'go'} into the last folder on the way.`
        : '') +
      elsewhere(p) +
      ' Folders you named yourself keep their names. The models do not change.',
    confirmLabel: p.moved ? 'Sort' : 'Update folders'
  }
}

export function sortedText(p: FolderSorting): string {
  return p.moved
    ? `${count(p.moved, 'model')} sorted into “${p.folder}” on the Overview.`
    : `The folders in “${p.folder}” on the Overview follow the tree again.`
}
