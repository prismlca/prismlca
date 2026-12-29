/**
 * A model a batch run created is filed in its portfolio's folder of the model list, by its product's place in the
 * portfolio's tree. Which folder that is, and which have to be made, the backend decides in one write
 * (orchestration/filing.py), so workers side by side never make one twice and a stopped run leaves nothing half
 * sorted.
 *
 * Where a model sits changes nothing a model is. So nothing that goes wrong here ends a product's build: the
 * model stays where it was created and the run goes on.
 */
import { call, type Transport } from './coreCalls'

/** File a model a run just created. Safe to repeat. */
export async function fileInPortfolioFolder(
  api: Transport,
  portfolioId: string | undefined,
  productId: string,
  database: string
): Promise<void> {
  if (!portfolioId) return
  try {
    await call(
      api,
      'POST',
      `/api/v1/orchestration/portfolios/${encodeURIComponent(portfolioId)}/folder/file`,
      {
        product_id: productId,
        database
      }
    )
  } catch {
    // A refusal or a lost connection: the model is where it was created, and that is a complete model. What the
    // build itself needs fails at its own next request, with its own words.
  }
}
