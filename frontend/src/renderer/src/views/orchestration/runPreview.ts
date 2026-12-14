/**
 * What the confirmation before a batch run says about its money: how many products are built at once,
 * what each may spend, and how far over its budget the run can end at most — the requests still in flight
 * when a product's cap trips, which the run holds back from its budget (main/orchestration/costs.ts). That
 * bound rests on what a request has cost so far, so the sentence says so. The requests in flight are limited
 * for the run as a whole, not per product, which the text says where more than one product is built at once.
 * And which products it builds first: a family's pilots, before a person releases the rest of it; where the
 * models it creates are found afterwards; and what of the portfolio the run sends to the AI provider.
 */
import type { RunPreview } from '../../../../shared/orchestration'
import { usd } from './runApi'

/** Requests in flight per product being built, shared by all of them (main/orchestration/costs.ts, LEGS_AT_ONCE). */
const LEGS_AT_ONCE = 3

const MAX_NAMED = 6

/** Which products the run builds first, and when the rest follow (pilots.py in the backend). */
export function pilotText(p: RunPreview): string {
  const pilots = p.pilots ?? []
  const followers = p.followers ?? 0
  const cap = usd(p.followerCapUsd ?? p.capUsd)
  if (!followers) return ''
  if (!pilots.length)
    return followers === 1
      ? ` The product belongs to a family released before: it is built from what that settled, with a cap of ${cap}.`
      : ` All ${followers} products belong to families released before: they are built from what those settled, each with a cap of ${cap}.`
  const names = pilots.slice(0, MAX_NAMED).map((x) => x.product ?? 'a product')
  const more = pilots.length > MAX_NAMED ? ` and ${pilots.length - MAX_NAMED} more` : ''
  return (
    ` It builds ${pilots.length === 1 ? 'one pilot' : `${pilots.length} pilots`} first (${names.join(', ')}${more}) ` +
    `and then waits for you: the other ${followers === 1 ? 'product' : `${followers} products`} of a family ` +
    `are built only once you have looked at its pilots and released it, each with a cap of ${cap}.`
  )
}

/** What leaves the computer once the run starts, and for whom: said at the click that sends it, not only in the
 *  privacy notice. */
export function sentText(provider: string): string {
  return (
    ` What goes to ${provider}: for each product, all the data delivered for it, the profile, the fixed rules and ` +
    'the knowledge that applies to it — for a product that follows its family’s pilots also how a released model ' +
    'of its family is built, unless “Learn from released models” is off. The AI then works on its model the way ' +
    'the chat does. The privacy notice in Settings says more.'
  )
}

/** Where the models the run creates are found (main/orchestration/portfolioFolder.ts). The folder is named
 *  after the portfolio when it is made and a person may rename it, so the sentence names no name. */
export const FILED_TEXT =
  ' The models it creates are filed together in the portfolio’s folder on the Overview.'

export function previewText(p: RunPreview, provider?: string): string {
  return moneyText(p) + pilotText(p) + FILED_TEXT + (provider ? sentText(provider) : '')
}

function moneyText(p: RunPreview): string {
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
