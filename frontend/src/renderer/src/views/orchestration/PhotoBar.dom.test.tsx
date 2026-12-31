import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'

import { setAS } from '../../lib/appSettings'
import { renderWithPrism } from '../../test/render'
import PhotoBar from './PhotoBar'
import ProductPhoto from './ProductPhoto'

const OVERVIEW = {
  saved: 0,
  failed: 1,
  refused: 1,
  waiting: ['1', '2', '3'].map((id) => ({ id, url: `https://a.example/${id}`, host: 'a.example' })),
  hosts: [
    { host: 'a.example', photos: 2 },
    { host: 'odd.example', photos: 1 }
  ],
  failures: [{ key: 'V-1', reason: 'The server answered 404.' }]
}
const ROUTES = { 'GET /api/v1/orchestration/portfolios/pf/photos': () => OVERVIEW }

afterEach(() => {
  cleanup()
  setAS({ productPhotosEnabled: false })
})

describe('PhotoBar', () => {
  it('offers nothing to click while the switch is off, and says where it is', async () => {
    renderWithPrism(<PhotoBar portfolioId="pf" rev={0} onFinished={() => {}} />, { routes: ROUTES })
    expect(await screen.findByText(/photos from the web are off/)).toBeTruthy()
    expect(screen.queryByRole('button')).toBeNull()
  })

  it('names the servers first and fetches from the ticked ones only', async () => {
    const user = userEvent.setup()
    const fetchPhotos = vi.fn(async () => ({ portfolioId: 'pf', done: 2, total: 2, saved: 1, failed: 1 }))
    const onFinished = vi.fn()
    renderWithPrism(<PhotoBar portfolioId="pf" rev={0} onFinished={onFinished} />, {
      routes: ROUTES,
      overrides: {
        orchestration: { fetchPhotos, onPhotoProgress: () => () => {} }
      } as never
    })
    act(() => setAS({ productPhotosEnabled: true }))
    await user.click(await screen.findByRole('button', { name: 'Fetch 3 photos…' }))
    expect(fetchPhotos).not.toHaveBeenCalled()
    await user.click(screen.getByRole('checkbox', { name: 'Fetch from odd.example' }))
    await user.click(screen.getByRole('button', { name: 'Fetch 2 photos' }))
    expect(fetchPhotos).toHaveBeenCalledWith('pf', ['a.example'])
    expect(await screen.findByText('1 photo saved, 1 could not be fetched.')).toBeTruthy()
    expect(onFinished).toHaveBeenCalled()
  })
})

describe('ProductPhoto', () => {
  it('shows the photo saved before while a new address waits', async () => {
    renderWithPrism(
      <ProductPhoto
        productId="p"
        name="Soap"
        photo={{
          state: 'waiting',
          reason: null,
          saved: {
            sha256: 'a',
            width: 9,
            height: 9,
            bytes: 9,
            url: 'https://a.example/x',
            fetched_at: '2026-01-03T18:00:00Z',
            current: false
          }
        }}
      />,
      { routes: { 'GET /api/v1/orchestration/products/p/photo': () => ({ data_b64: '/9j/' }) } }
    )
    await waitFor(() =>
      expect(screen.getByRole('img', { name: 'Photo of Soap' }).getAttribute('src')).toBe(
        'data:image/jpeg;base64,/9j/'
      )
    )
    expect(screen.getByText(/from an earlier delivery/)).toBeTruthy()
    expect(screen.getByText('The new photo is not fetched yet.')).toBeTruthy()
  })
})
