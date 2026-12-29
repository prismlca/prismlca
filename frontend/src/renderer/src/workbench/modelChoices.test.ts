import { describe, expect, it } from 'vitest'
import type { DatabaseInfo } from '../lib/api'
import type { FolderState } from '../lib/modelFolders'
import { findChoices, modelChoices, RECENTS_SHOWN, SIBLINGS_SHOWN, startChoices } from './modelChoices'

const db = (name: string, kind = 'foreground', read_only = false): DatabaseInfo =>
  ({ name, kind, read_only }) as DatabaseInfo
const models = (...names: string[]): DatabaseInfo[] => names.map((n) => db(n))
const names = (list: { name: string }[]): string[] => list.map((c) => c.name)

// Two folders called "Bottles", in different places.
const filed = (of: Record<string, string>, status: FolderState['status'] = 'ready'): FolderState => ({
  folders: [
    { id: 'p', name: 'Packaging' },
    { id: 'pb', name: 'Bottles', parent: 'p' },
    { id: 's', name: 'Suppliers' },
    { id: 'sb', name: 'Bottles', parent: 's' }
  ],
  of,
  maxDepth: 4,
  status
})

describe('modelChoices', () => {
  it('offers the models only: no background database, no library', () => {
    const all = [db('mine'), db('ecoinvent', 'background', true), db('My processes', 'library')]
    expect(names(modelChoices(all, filed({})))).toEqual(['mine'])
  })

  it('claims no folder before the folders are read', () => {
    for (const status of ['loading', 'failed'] as const)
      expect(modelChoices(models('a'), filed({ a: 'pb' }, status))[0]).toEqual({
        name: 'a',
        folder: null,
        path: ''
      })
    expect(modelChoices(models('a'), filed({ a: 'pb' }))[0].path).toBe('Packaging / Bottles')
  })
})

describe('startChoices', () => {
  it('lists the very folder of the open model, the open one first, without subfolders or namesakes', () => {
    const list = modelChoices(
      models('a', 'b', 'c', 'namesake', 'above', 'loose'),
      filed({ a: 'pb', b: 'pb', c: 'pb', namesake: 'sb', above: 'p' })
    )
    const start = startChoices(list, 'b', [], false)
    expect(names(start.siblings)).toEqual(['b', 'a', 'c'])
    expect(start.folder?.folder.id).toBe('pb')
    expect(names(startChoices(list, 'above', [], false).siblings)).toEqual(['above'])
  })

  it('has no folder group for a model in none, and does not gather the other loose ones', () => {
    const start = startChoices(modelChoices(models('a', 'b'), filed({})), 'a', ['a', 'b'], false)
    expect(start.folder).toBeNull()
    expect(start.siblings).toEqual([])
    expect(names(start.recents)).toEqual(['b'])
  })

  it('shows no model twice, none that is gone, and the newest five', () => {
    const loose = ['r1', 'r2', 'r3', 'r4', 'r5', 'r6']
    const list = modelChoices(models('a', 'b', ...loose), filed({ a: 'pb', b: 'pb' }))
    const start = startChoices(list, 'a', ['a', 'deleted', 'b', ...loose], false)
    expect(names(start.recents)).toEqual(loose.slice(0, RECENTS_SHOWN))
  })

  it('keeps a recent model in sight that a long folder folds away, until the folder is shown whole', () => {
    const many = Array.from({ length: SIBLINGS_SHOWN + 4 }, (_, i) => `m${String(i).padStart(2, '0')}`)
    const last = many[many.length - 1]
    const list = modelChoices(models(...many), filed(Object.fromEntries(many.map((m) => [m, 'pb']))))
    expect(names(startChoices(list, 'm00', [last, 'm01'], false).recents)).toEqual([last])
    expect(startChoices(list, 'm00', [last, 'm01'], true).recents).toEqual([])
  })
})

describe('findChoices', () => {
  const list = modelChoices(
    models('Glass 0.5 l', 'PET 1 l', 'Shampoo', 'old PET', 'plinth element'),
    filed({ 'Glass 0.5 l': 'pb', 'PET 1 l': 'pb', 'old PET': 'sb' })
  )

  it('searches name and path together, so two folders of one name are told apart', () => {
    expect(names(findChoices(list, 'pack bott'))).toEqual(['Glass 0.5 l', 'PET 1 l'])
    expect(names(findChoices(list, 'suppliers pet'))).toEqual(['old PET'])
    expect(findChoices(list, 'nowhere')).toEqual([])
  })

  it('puts a name that starts with the search first, and takes letters merely in order only for want of better', () => {
    expect(names(findChoices(list, 'pet'))).toEqual(['PET 1 l', 'old PET'])
    expect(names(findChoices(list, 'plthel'))).toEqual(['plinth element'])
  })
})
