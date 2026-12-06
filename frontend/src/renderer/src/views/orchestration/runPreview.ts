/**
 * What the confirmation before a batch run says about its money: how many products are built at once,
 * what each may spend, and how far over its budget the run can end at most — the requests still in flight
 * when a product's cap trips, which the run holds back from its budget (main/orchestration/costs.ts). That
 * bound rests on what a request has cost so far, so the sentence says so. The requests in flight are limited
 * for the run as a whole, not per product, which the text says where more than one product is built at once.
 */
import type { RunPreview } from '../../../../shared/orchestration'
import { usd } from './runApi'

/** Requests in flight per product being built, shared by all of them (main/orchestration/costs.ts, LEGS_AT_ONCE). */
const LEGS_AT_ONCE = 3

export function previewText(p: RunPreview): string {
  const atOnce =
    p.workers === 1 ? 'One product is built at a time' : `Up to ${p.workers} products are built at a time`
  const basis =
    p.requests > 0 && p.surchargeUsd > p.capUsd * 0.1 + 0.005
      ? `three requests as dear as the dearest so far, ${usd(p.dearestUsd)}`
      : 'a tenth of the cap, until runs of this portfolio have shown what a request costs'
  const inFlight = `${usd(p.surchargeUsd)} for requests still in flight when its cap trips (${basis})`
  // One product's turn can run more requests at once than three (research legs side by side) while the
  // others run fewer: the limit is the run's, so the margin holds for the run, not for each product.
  const shared =
    p.workers > 1
      ? 'The run lets three requests per product being built run at once, shared by all of them: one ' +
        'product can have more in flight and end further above its cap, while the others have fewer. '
      : ''
  if (!p.budgetUsd)
    return (
      `${atOnce}; each may spend up to its cap of ${usd(p.capUsd)}, plus about ${inFlight}. ${shared}` +
      `The profile sets no budget for the run: ${p.products} products may cost up to ` +
      `${usd(p.products * (p.capUsd + p.surchargeUsd))} if every one spends its whole cap.`
    )
  return (
    `${atOnce}; each may spend up to its cap of ${usd(p.capUsd)}. The run’s budget is ${usd(p.budgetUsd)}. ` +
    `Each product being built holds back another ${inFlight}, so the run starts no product the budget ` +
    `cannot hold. ${shared}At worst it ends ${usd(p.overrunUsd)} over its budget, as long as no request costs more ` +
    `than ${usd(p.surchargeUsd / LEGS_AT_ONCE)}; a dearer one raises what the products after it hold back.`
  )
}
