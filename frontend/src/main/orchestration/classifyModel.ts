/**
 * The model of a portfolio's "Classification" role: it proposes the products' families, and sorts knowledge entries by
 * the families they concern (knowledgeSorting.ts).
 */
import { getActiveProvider } from '../ai/providers/state'
import { providerDefaults } from '../ai/roleDefaults'
import { modelForActive } from '../ipc/shared'
import { getSettings } from '../settings'
import type { Transport } from './coreCalls'

/** The profile's choice, else the import matcher's, else the provider's default for matching. A choice made under
 *  another provider reads as not set. */
export async function classifyModel(api: Transport, portfolioId: string): Promise<string> {
  const { status, body } = await api(
    'GET',
    `/api/v1/orchestration/portfolios/${encodeURIComponent(portfolioId)}/profile`
  )
  const chosen =
    status < 400 ? (body as { body?: { roles?: { classify?: string } } } | null)?.body?.roles?.classify : ''
  return (
    modelForActive(chosen || undefined) ||
    modelForActive(getSettings().matchModel) ||
    providerDefaults(getActiveProvider()).match
  )
}
