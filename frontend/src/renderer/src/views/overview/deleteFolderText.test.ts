import { expect, it } from 'vitest'
import { folderTree } from '../../../../shared/folderTree'
import { deleteFolderText } from './deleteFolderText'

const tree = folderTree([
  { id: 'a', name: 'Archive' },
  { id: 'b', name: 'Bottles', parent: 'p' },
  { id: 'g', name: 'archive', parent: 'b' },
  { id: 'j', name: 'Jars', parent: 'p' },
  { id: 'p', name: 'Packaging' }
])
const text = (id: string, models: number): string => deleteFolderText(tree, tree.nodes.get(id)!, models)

it('says where what is in the folder goes', () => {
  expect(text('j', 0)).toBe('Delete the empty folder “Jars”?')
  expect(text('a', 1)).toBe('Delete the folder “Archive”?\n\nThe model in it is kept — back to Unsorted.')
  expect(text('p', 3)).toBe(
    'Delete the folder “Packaging”?\n\nThe 3 models in it are kept — back to Unsorted. ' +
      'The 2 subfolders are kept with everything in them and moved to the top level.'
  )
  expect(text('b', 2)).toBe(
    'Delete the folder “Bottles”?\n\nThe subfolder and the 2 models in it are kept and moved up into “Packaging”.'
  )
})

it('says so when a subfolder will be given another name', () => {
  const clash = folderTree([
    { id: 'x', name: 'Jars' },
    { id: 'p', name: 'Packaging' },
    { id: 'j', name: 'jars', parent: 'p' }
  ])
  expect(deleteFolderText(clash, clash.nodes.get('p')!, 0)).toContain('already taken there gets a number')
})
