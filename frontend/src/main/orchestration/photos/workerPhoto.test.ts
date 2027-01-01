import { beforeEach, describe, expect, it, vi } from 'vitest'

const settings = vi.hoisted(() => ({ productPhotosEnabled: true }))
vi.mock('../../settings', () => ({ getSettings: () => settings }))

import { workerPhoto } from './workerPhoto'

const product = { id: 'p1', key: 'V-1', revision: 'r', fields: {}, provenance: {}, photo: true }
const OWN = { status: 200, body: { data_b64: '/9j/', current: true, url: 'https://a' } }
const api = vi.fn(async (_method: string, _path: string) => OWN)

beforeEach(() => {
  api.mockReset()
  api.mockResolvedValue(OWN)
  settings.productPhotosEnabled = true
})

describe('workerPhoto', () => {
  it('hands on the picture without its address', async () => {
    expect(await workerPhoto(api, product)).toEqual({ data_b64: '/9j/', current: true })
  })

  it('brings the photo of the copied model’s product, and goes on without one it cannot read', async () => {
    api.mockImplementation(async (_m: string, path: string) => ({
      status: 200,
      body: { data_b64: path.includes('/p0/') ? 'COPY' : '/9j/', current: true, url: 'https://a' }
    }))
    expect(await workerPhoto(api, product, 'p0')).toEqual({
      data_b64: '/9j/',
      current: true,
      copiedFrom: 'COPY'
    })
    api.mockImplementation(async (_m: string, path: string) =>
      path.includes('/p0/') ? ({ status: 404, body: {} } as never) : OWN
    )
    expect(await workerPhoto(api, product, 'p0')).toEqual({ data_b64: '/9j/', current: true })
  })

  it('asks for nothing with the switch off or without a saved photo', async () => {
    expect(await workerPhoto(api, { ...product, photo: false })).toBeUndefined()
    settings.productPhotosEnabled = false
    expect(await workerPhoto(api, product, 'p0')).toBeUndefined()
    expect(api).not.toHaveBeenCalled()
  })

  it('lets the work go on without a photo that cannot be read', async () => {
    api.mockResolvedValueOnce({ status: 404, body: {} } as never)
    expect(await workerPhoto(api, product)).toBeUndefined()
  })
})
