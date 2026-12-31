/**
 * The saved photo an AI worker gets of the product it works on (ai/productPhoto.ts). Only while "Product photos from the
 * web" is on: the switch says that a photo goes to the AI provider, so a workspace that came from elsewhere with
 * photos in it sends none where nobody switched it on. A photo that cannot be read is left out; the work goes on
 * without it, as for a product that has none.
 */
import type { ProductPhoto } from '../../ai/productPhoto'
import { getSettings } from '../../settings'
import { call, type Transport } from '../coreCalls'
import type { Briefing } from '../runRecords'

export async function workerPhoto(
  api: Transport,
  product: Briefing['product']
): Promise<ProductPhoto | undefined> {
  if (!product.photo || !getSettings().productPhotosEnabled) return undefined
  try {
    const r = await call<ProductPhoto>(
      api,
      'GET',
      `/api/v1/orchestration/products/${encodeURIComponent(product.id)}/photo`
    )
    return { data_b64: r.data_b64, current: r.current }
  } catch {
    return undefined
  }
}
