/**
 * What the buttons that ask a model for a work order's filter or plan say before they are pressed: the model that
 * answers and about what one proposal costs (main/orchestration/workOrderIpc.ts). Read only while a draft is open —
 * the estimate can ask OpenRouter for the model's price — and again when the chat model changes in Settings, since
 * it is the model that answers.
 */
import { useEffect, useState } from 'react'

import type { ProposalEstimate } from '../../../../shared/orchestration'
import { useAppSettings } from '../../lib/appSettings'
import { estimateSuffix } from './estimateText'

export function useProposalEstimate(
  portfolioId: string,
  draftOpen: boolean
): { filter: string; plan: string } | null {
  const { provider, model } = useAppSettings()
  const [estimate, setEstimate] = useState<ProposalEstimate | null>(null)

  useEffect(() => {
    if (!draftOpen) return
    let live = true
    window.prism.orchestration
      .estimateProposals(portfolioId)
      .then((e) => live && setEstimate(e.error ? null : e))
      .catch(() => live && setEstimate(null))
    return () => {
      live = false
    }
  }, [portfolioId, draftOpen, provider, model])

  if (!estimate) return null
  return {
    filter: estimateSuffix(estimate.modelLabel, estimate.filterUsd),
    plan: estimateSuffix(estimate.modelLabel, estimate.planUsd)
  }
}
