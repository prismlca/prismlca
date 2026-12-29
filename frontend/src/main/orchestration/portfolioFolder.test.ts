import { describe, expect, it } from 'vitest'

import { fileInPortfolioFolder } from './portfolioFolder'
import { fakeBackend, Refusal } from './test/fakeBackend'

/**
 * The portfolio's folder in the model list: made once, found again, made anew after a person deleted it —
 * and never a reason for a product's build to end.
 */

const NOTE = '/api/v1/orchestration/portfolios/'

/** A model list with folders and a portfolio's note of its own, as the two backends keep them. */
function world(start: {
  name?: string
  noted?: string | null
  folders?: Array<{ id: string; name: string; parent?: string }>
  of?: Record<string, string>
  models?: string[]
}) {
  const state = {
    noted: start.noted ?? null,
    folders: [...(start.folders ?? [])],
    of: { ...(start.of ?? {}) } as Record<string, string>
  }
  const backend = fakeBackend({
    [`GET ${NOTE}`]: () => ({
      name: start.name ?? 'Drugstore',
      folder_id: state.noted,
      models: start.models ?? []
    }),
    [`POST ${NOTE}`]: (b) => {
      state.noted = b.folder_id
      return { folder_id: b.folder_id }
    },
    'GET /api/v1/databases/folders': () => ({ folders: [...state.folders], of: { ...state.of } }),
    'POST /api/v1/databases/folders': (b) => {
      if (state.folders.some((f) => !f.parent && f.name.toLowerCase() === b.name.toLowerCase()))
        throw new Refusal(409, `A folder named '${b.name}' already exists.`, 'folder_exists')
      const folder = { id: `f-${state.folders.length + 1}`, name: b.name }
      state.folders.push(folder)
      return folder
    },
    'POST /api/v1/databases/folders/assign': (b) => {
      if (!state.folders.some((f) => f.id === b.folder_id)) throw new Refusal(404, 'Folder not found.')
      state.of[b.database] = b.folder_id
      return {}
    }
  })
  return { state, ...backend }
}

const running = (): boolean => false

const created = (seen: Array<{ method: string; path: string }>): number =>
  seen.filter((s) => s.method === 'POST' && s.path === '/api/v1/databases/folders').length

describe('the portfolio’s folder', () => {
  it('is made with the portfolio’s name for its first model, and noted', async () => {
    const { api, state } = world({})
    await fileInPortfolioFolder(api, 'p-1', 'Shampoo 250 ml', running)
    expect(state.folders).toEqual([{ id: 'f-1', name: 'Drugstore' }])
    expect(state.noted).toBe('f-1')
    expect(state.of).toEqual({ 'Shampoo 250 ml': 'f-1' })
  })

  it('is the noted one from then on, whatever a person called it since', async () => {
    const { api, state, seen } = world({ noted: 'f-9', folders: [{ id: 'f-9', name: 'Client A, 2026' }] })
    await fileInPortfolioFolder(api, 'p-1', 'Soap bar', running)
    expect(created(seen)).toBe(0)
    expect(state.of).toEqual({ 'Soap bar': 'f-9' })
  })

  it('is made again when a person deleted it', async () => {
    const { api, state } = world({ noted: 'gone', folders: [{ id: 'f-1', name: 'Mine' }] })
    await fileInPortfolioFolder(api, 'p-1', 'Soap bar', running)
    expect(state.folders.map((f) => f.name)).toEqual(['Mine', 'Drugstore'])
    expect(state.noted).toBe('f-2')
    expect(state.of).toEqual({ 'Soap bar': 'f-2' })
  })

  it('takes a folder that already carries the portfolio’s name instead of a second one', async () => {
    const { api, state, seen } = world({ folders: [{ id: 'f-7', name: 'drugstore' }] })
    await fileInPortfolioFolder(api, 'p-1', 'Soap bar', running)
    expect(created(seen)).toBe(0)
    expect(state.noted).toBe('f-7')
    expect(state.of).toEqual({ 'Soap bar': 'f-7' })
  })

  it('is never a folder inside another that happens to have the name', async () => {
    const mine = [
      { id: 'f-1', name: 'Clients' },
      { id: 'f-2', name: 'Drugstore', parent: 'f-1' }
    ]
    const { api, state } = world({ folders: mine })
    await fileInPortfolioFolder(api, 'p-1', 'Soap bar', running)
    expect(state.folders).toEqual([...mine, { id: 'f-3', name: 'Drugstore' }])
    expect(state.of).toEqual({ 'Soap bar': 'f-3' })
  })

  it('stays the noted one after a person moved it into another folder', async () => {
    const { api, state, seen } = world({
      noted: 'f-2',
      folders: [
        { id: 'f-1', name: 'Clients' },
        { id: 'f-2', name: 'Drugstore', parent: 'f-1' }
      ]
    })
    await fileInPortfolioFolder(api, 'p-1', 'Soap bar', running)
    expect(created(seen)).toBe(0)
    expect(state.of).toEqual({ 'Soap bar': 'f-2' })
  })

  it('made new, takes in the portfolio’s earlier models that sit in no folder — and only those', async () => {
    const { api, state } = world({
      folders: [{ id: 'f-1', name: 'Reviewed' }],
      of: { 'Soap A': 'f-1' },
      models: ['Soap A', 'Soap B']
    })
    await fileInPortfolioFolder(api, 'p-1', 'Soap C', running)
    expect(state.of).toEqual({ 'Soap A': 'f-1', 'Soap B': 'f-2', 'Soap C': 'f-2' })
  })

  it('leaves a model a person moved out of the folder where it is', async () => {
    const { api, state } = world({
      noted: 'f-1',
      folders: [{ id: 'f-1', name: 'Drugstore' }],
      models: ['Soap A']
    })
    await fileInPortfolioFolder(api, 'p-1', 'Soap B', running)
    expect(state.of).toEqual({ 'Soap B': 'f-1' })
  })

  it('is made once when several workers provide their models at the same time', async () => {
    const { api, state, seen } = world({})
    await Promise.all(['A', 'B', 'C', 'D'].map((m) => fileInPortfolioFolder(api, 'p-1', m, running)))
    expect(created(seen)).toBe(1)
    expect(state.of).toEqual({ A: 'f-1', B: 'f-1', C: 'f-1', D: 'f-1' })
  })

  it('never ends the build: a refusal leaves the model where it was created', async () => {
    const { api, seen } = fakeBackend({
      [`GET ${NOTE}`]: () => {
        throw new Refusal(404, 'That portfolio is not in this workspace.', 'portfolio_missing')
      }
    })
    await expect(fileInPortfolioFolder(api, 'p-1', 'Soap bar', running)).resolves.toBeUndefined()
    expect(seen.some((s) => s.path.includes('/folders/assign'))).toBe(false)
  })

  it('never ends the build on a lost connection either', async () => {
    const api = async (): Promise<never> => {
      throw new Error('socket hang up')
    }
    await expect(fileInPortfolioFolder(api, 'p-1', 'Soap bar', running)).resolves.toBeUndefined()
  })

  it('stopped while it takes in earlier models, files its own and takes the rest in with the next', async () => {
    const { api, state, seen } = world({ models: ['Soap A', 'Soap B', 'Soap C'] })
    // Stopped once the first earlier model is filed.
    const stopped = (): boolean => seen.filter((s) => s.path.endsWith('/folders/assign')).length >= 1
    await fileInPortfolioFolder(api, 'p-2', 'Soap D', stopped)
    expect(state.noted).toBe('f-1')
    expect(state.of).toEqual({ 'Soap A': 'f-1', 'Soap D': 'f-1' })

    // A person renames the folder before the run goes on: still the one.
    state.folders[0].name = 'Client A'
    await fileInPortfolioFolder(api, 'p-2', 'Soap E', running)
    expect(created(seen)).toBe(1)
    expect(state.of).toEqual({
      'Soap A': 'f-1',
      'Soap B': 'f-1',
      'Soap C': 'f-1',
      'Soap D': 'f-1',
      'Soap E': 'f-1'
    })
  })

  it('takes the earlier models in only when the folder is made, not at every model', async () => {
    const { api, state } = world({
      noted: 'f-1',
      folders: [{ id: 'f-1', name: 'Drugstore' }],
      models: ['Soap A', 'Soap B']
    })
    await fileInPortfolioFolder(api, 'p-3', 'Soap C', running)
    await fileInPortfolioFolder(api, 'p-3', 'Soap D', running)
    expect(state.of).toEqual({ 'Soap C': 'f-1', 'Soap D': 'f-1' })
  })

  it('does nothing for a briefing that names no portfolio', async () => {
    const { api, seen } = fakeBackend({})
    await fileInPortfolioFolder(api, undefined, 'Soap bar', running)
    expect(seen).toEqual([])
  })
})
