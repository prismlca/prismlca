/**
 * The saved photo an AI worker gets of the product it works on (ai/productPhoto.ts). Only while "Product photos from the
 * web" is on: the switch says that a photo goes to the AI provider, so a workspace that came from elsewhere with
 * photos in it sends none where nobody switched it on. A photo that cannot be read is left out; the work goes on
 * without it, as for a product that has none.
 *
 * A model still being built from a copy gets the photo of the copied model's product beside its own.
 */
import type { ProductPhoto } from '../../ai/productPhoto'
import { getSettings } from '../../settings'
import { call, type Transport } from '../coreCalls'
import type { Briefing } from '../runRecords'

export async function workerPhoto(
  api: Transport,
  product: Briefing['product'],
  copiedFrom?: string
): Promise<ProductPhoto | undefined> {
  if (!product.photo || !getSettings().productPhotosEnabled) return undefined
  const [own, other] = await Promise.all([
    savedPhoto(api, product.id),
    copiedFrom ? savedPhoto(api, copiedFrom) : undefined
  ])
  return (
    own && { data_b64: own.data_b64, current: own.current, ...(other ? { copiedFrom: other.data_b64 } : {}) }
  )
}

/** A product's saved photo; undefined when it has none, or it cannot be read. */
async function savedPhoto(api: Transport, productId: string): Promise<ProductPhoto | undefined> {
  try {
    return await call<ProductPhoto>(
      api,
      'GET',
      `/api/v1/orchestration/products/${encodeURIComponent(productId)}/photo`
    )
  } catch {
    return undefined
  }
}
