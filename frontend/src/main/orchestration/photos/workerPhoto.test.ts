import { beforeEach, describe, expect, it, vi } from 'vitest'

const settings = vi.hoisted(() => ({ productPhotosEnabled: true }))
vi.mock('../../settings', () => ({ getSettings: () => settings }))

import { workerPhoto } from './workerPhoto'

const product = { id: 'p1', key: 'V-1', revision: 'r', fields: {}, provenance: {}, photo: true }
const api = vi.fn(async () => ({ status: 200, body: { data_b64: '/9j/', current: true, url: 'https://a' } }))

beforeEach(() => {
  api.mockClear()
  settings.productPhotosEnabled = true
})

describe('workerPhoto', () => {
  it('hands on the picture without its address', async () => {
    expect(await workerPhoto(api, product)).toEqual({ data_b64: '/9j/', current: true })
  })

  it('asks for nothing with the switch off or without a saved photo', async () => {
    expect(await workerPhoto(api, { ...product, photo: false })).toBeUndefined()
    settings.productPhotosEnabled = false
    expect(await workerPhoto(api, product)).toBeUndefined()
    expect(api).not.toHaveBeenCalled()
  })

  it('lets the work go on without a photo that cannot be read', async () => {
    api.mockResolvedValueOnce({ status: 404, body: {} } as never)
    expect(await workerPhoto(api, product)).toBeUndefined()
  })
})
