/**
 * A portfolio's product photos as the page reads them (backend orchestration/photo_routes.py): what waits and from which
 * servers, and a product's saved photo. Fetching runs in the main process (window.prism.orchestration.fetchPhotos).
 */
import { api } from '../../lib/api'

const BASE = '/api/v1/orchestration'

export interface PhotoOverview {
  saved: number
  /** Of the waiting ones: how many failed before. */
  failed: number
  /** Addresses that are no https address: never fetched. */
  refused: number
  waiting: { id: string; url: string; host: string }[]
  /** The servers of the waiting photos, most photos first. */
  hosts: { host: string; photos: number }[]
  failures: { key: string; reason: string | null }[]
}

/** What the product detail says of a product's photo (orchestration/photos.py of_product). */
export interface ProductPhotoState {
  /** Of the current address; null when the latest delivery gave none. */
  state: 'waiting' | 'saved' | 'failed' | null
  reason: string | null
  saved: {
    sha256: string
    width: number
    height: number
    bytes: number
    url: string
    fetched_at: string
    /** It is the photo of the current address, not of an earlier one. */
    current: boolean
  } | null
}

export const photosOf = (portfolioId: string): Promise<PhotoOverview> =>
  api<PhotoOverview>('GET', `${BASE}/portfolios/${encodeURIComponent(portfolioId)}/photos`)

export const productPhoto = (productId: string): Promise<{ data_b64: string }> =>
  api<{ data_b64: string }>('GET', `${BASE}/products/${encodeURIComponent(productId)}/photo`)
