import { describe, expect, it } from 'vitest'
import { fileModels, folderChoices, folderTree, pathLabel, pathTo } from './folderTree'

/** As the backend lists them: alphabetical, not in tree order. */
const FOLDERS = [
  { id: 'b1', name: 'Bottles', parent: 'p' },
  { id: 'b2', name: 'Bottles', parent: 'd' },
  { id: 'd', name: 'Drinks' },
  { id: 'g', name: 'Glass', parent: 'b1' },
  { id: 'p', name: 'Packaging' }
]
const tree = folderTree(FOLDERS)

describe('the folder tree', () => {
  it('knows each folder’s level and path', () => {
    expect(tree.top.map((n) => n.folder.id)).toEqual(['d', 'p'])
    expect([...tree.nodes.values()].map((n) => n.level)).toEqual([2, 2, 1, 3, 1])
    expect(pathTo(tree.nodes.get('g')).map((n) => n.folder.id)).toEqual(['p', 'b1', 'g'])
    expect(pathTo(undefined)).toEqual([])
    expect(pathLabel(tree.nodes.get('g')!)).toBe('Packaging / Bottles / Glass')
  })

  it('offers folders by path, each followed by its subfolders', () => {
    expect(folderChoices(tree)).toEqual([
      { id: 'd', label: 'Drinks', level: 1 },
      { id: 'b2', label: 'Drinks / Bottles', level: 2 },
      { id: 'p', label: 'Packaging', level: 1 },
      { id: 'b1', label: 'Packaging / Bottles', level: 2 },
      { id: 'g', label: 'Packaging / Bottles / Glass', level: 3 }
    ])
  })

  it('files models once each and counts them in every folder around', () => {
    const models = ['jar', 'crate', 'can', 'lost', 'new'].map((name) => ({ name }))
    const filed = fileModels(tree, models, { jar: 'g', crate: 'b1', can: 'p', lost: 'gone' })
    const names = (id: string): string[] => filed.directlyIn(id).map((m) => m.name)
    expect([names('g'), names('b1'), names('p'), names('d')]).toEqual([['jar'], ['crate'], ['can'], []])
    expect(['g', 'b1', 'p', 'b2'].map(filed.countIn)).toEqual([1, 2, 3, 0])
    // A folder that is not there keeps no model from being listed.
    expect(filed.loose.map((m) => m.name)).toEqual(['lost', 'new'])
  })
})
