import { describe, expect, it, vi } from 'vitest'
import { fireEvent, screen, waitFor } from '@testing-library/react'

import { renderWithPrism } from '../../test/render'
import type { FolderSorting } from './api'
import SortIntoFolders from './SortIntoFolders'

const B = '/api/v1/orchestration/portfolios/pf/folder'
const plan = (over: Partial<FolderSorting> = {}): FolderSorting => ({
  folder: 'Drugstore',
  models: 12,
  moved: 0,
  elsewhere: 0,
  higher: 0,
  made: 0,
  renamed: 0,
  removed: 0,
  put_back: 0,
  ...over
})

function show(preview: FolderSorting) {
  const sort = vi.fn(() => preview)
  const folders = vi.fn(() => ({ folders: [], of: {}, max_depth: 4 }))
  const say = vi.fn()
  renderWithPrism(<SortIntoFolders portfolioId="pf" onSay={say} onError={vi.fn()} />, {
    routes: { [`GET ${B}`]: preview, [`POST ${B}/sort`]: sort, 'GET /api/v1/databases/folders': folders }
  })
  fireEvent.click(screen.getByRole('button', { name: 'Sort into folders' }))
  return { sort, folders, say }
}

describe('sorting a portfolio’s models into folders', () => {
  it('says first how many models move and which stay, sorts on the answer and reads the model list again', async () => {
    const { sort, folders, say } = show(plan({ moved: 10, elsewhere: 2, higher: 1, made: 5 }))
    const dialog = await screen.findByRole('dialog', { name: 'Sort 10 models into folders?' })
    expect(dialog.textContent).toContain('This makes 5 folders.')
    expect(dialog.textContent).toContain('1 model is placed deeper in the tree than folders go')
    expect(dialog.textContent).toContain('2 models you moved to other folders stay there.')
    expect(sort).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Sort' }))
    await waitFor(() => expect(folders).toHaveBeenCalled())
    expect(sort).toHaveBeenCalledTimes(1)
    expect(say).toHaveBeenCalledWith('10 models sorted into “Drugstore” on the Overview.')
  })

  it('changes nothing on Cancel', async () => {
    const { sort } = show(plan({ moved: 1 }))
    await screen.findByRole('dialog', { name: 'Sort 1 model into folders?' })
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(sort).not.toHaveBeenCalled()
  })

  it('asks about folders alone when no model moves', async () => {
    show(plan({ renamed: 1, removed: 2 }))
    const dialog = await screen.findByRole('dialog', { name: 'Bring the folders up to date?' })
    expect(dialog.textContent).toContain('This renames 1 folder after the tree and removes 2 empty folders.')
  })

  it('offers to make a deleted folder again when no model changes its own', async () => {
    show(plan({ made: 1, put_back: 3 }))
    const dialog = await screen.findByRole('dialog', { name: 'Bring the folders up to date?' })
    expect(dialog.textContent).toContain('This makes 1 folder and puts 3 folders back in place.')
  })

  it.each([
    [plan(), 'Nothing to sort: the models are in “Drugstore” as the tree has them.'],
    [plan({ models: 0 }), 'There are no models to sort yet: Build models creates them.'],
    [
      plan({ elsewhere: 12 }),
      'Nothing to sort: all models of this portfolio are in folders you moved them to.'
    ]
  ])('asks nothing when there is nothing to do', async (preview, text) => {
    const { say } = show(preview)
    await waitFor(() => expect(say).toHaveBeenCalledWith(text))
    expect(screen.queryByRole('dialog')).toBeNull()
  })
})
