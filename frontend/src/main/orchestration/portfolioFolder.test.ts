import { describe, expect, it } from 'vitest'

import { fileInPortfolioFolder } from './portfolioFolder'
import { fakeBackend, Refusal } from './test/fakeBackend'

/** Filing a model a run created: one request, and never a reason for a product's build to end. */
describe('filing a model in its portfolio’s folder', () => {
  it('names the model and the product it was made for', async () => {
    const { api, seen } = fakeBackend({
      'POST /api/v1/orchestration/portfolios/': () => ({ folder_id: 'f-1' })
    })
    await fileInPortfolioFolder(api, 'p/1', 'prod-1', 'Shampoo 250 ml')
    expect(seen.map((s) => [s.path, s.body])).toEqual([
      [
        '/api/v1/orchestration/portfolios/p%2F1/folder/file',
        { product_id: 'prod-1', database: 'Shampoo 250 ml' }
      ]
    ])
  })

  it('never ends the build: a refusal leaves the model where it was created', async () => {
    const { api } = fakeBackend({
      'POST /api/v1/orchestration/portfolios/': () => {
        throw new Refusal(404, 'That portfolio is not in this workspace.', 'portfolio_missing')
      }
    })
    await expect(fileInPortfolioFolder(api, 'p-1', 'prod-1', 'Soap bar')).resolves.toBeUndefined()
  })

  it('never ends the build on a lost connection either', async () => {
    const api = async (): Promise<never> => {
      throw new Error('socket hang up')
    }
    await expect(fileInPortfolioFolder(api, 'p-1', 'prod-1', 'Soap bar')).resolves.toBeUndefined()
  })

  it('does nothing for a briefing that names no portfolio', async () => {
    const { api, seen } = fakeBackend({})
    await fileInPortfolioFolder(api, undefined, 'prod-1', 'Soap bar')
    expect(seen).toEqual([])
  })
})
