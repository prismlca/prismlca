/**
 * What the confirmation before a batch run says about its money: how many products are built at once,
 * what each may spend, and how far over its budget the run can end at most — the requests still in flight
 * when a product's cap trips, which the run holds back from its budget (main/orchestration/costs.ts). That
 * bound rests on what a request has cost so far, so the sentence says so. The requests in flight are limited
 * for the run as a whole, not per product, which the text says where more than one product is built at once.
 * And which products it builds first and why: a family's pilots, before a person or the run itself releases the rest of it,
 * and what then still holds the spending; where the
 * models it creates are found afterwards; and what of the portfolio the run sends to the AI provider. A cap the
 * profile leaves at 0 is no "no cap": the default holds then, and the sentence says so. Where the profile asks for
 * literature ranges, what each family's search is told — exactly, before anything is sent — and what it is expected
 * to cost.
 *
 * The start of a work order says the same of the targets an AI worker changes, and that the plan's steps cost
 * nothing.
 */
import type { RunPreview, WorkOrderPreview } from '../../../../shared/orchestration'
import { usd } from './runApi'

/** Requests in flight per product being built, shared by all of them (main/orchestration/costs.ts, LEGS_AT_ONCE). */
const LEGS_AT_ONCE = 3

const MAX_NAMED = 6

/** Why these products are the pilots, in the backend's words: each reason once, with the pilots it holds for. */
function whyText(pilots: NonNullable<RunPreview['pilots']>): string {
  const byReason = new Map<string, string[]>()
  for (const x of pilots) {
    const why = x.reason?.replace(/\.$/, '')
    if (why) byReason.set(why, [...(byReason.get(why) ?? []), x.product ?? 'a product'])
  }
  if (!byReason.size) return ''
  if (pilots.length === 1) return `\n\nWhy this one: ${[...byReason.keys()][0]}.`
  const each = [...byReason].map(
    ([why, names]) => `${names.length > 2 ? `${names.length} pilots` : names.join(' and ')}: ${why}`
  )
  return `\n\nWhy these: ${each.join('; ')}.`
}

/** Which products the run builds first, and when the rest follow (pilots.py in the backend). */
export function pilotText(p: RunPreview): string {
  const pilots = p.pilots ?? []
  const followers = p.followers ?? 0
  const capUsd = usd(p.followerCapUsd ?? p.capUsd)
  const cap =
    p.followerCapSource === 'pilot'
      ? `a pilot’s cap of ${capUsd} (the profile sets none for followers)`
      : p.followerCapSource === 'default'
        ? `the default cap of ${capUsd} (the profile sets no cap)`
        : `a cap of ${capUsd}`
  if (!followers) return ''
  if (!pilots.length)
    return followers === 1
      ? ` The product belongs to a family released before: it is built from what that settled, with ${cap}.`
      : ` All ${followers} products belong to families released before: they are built from what those settled, each with ${cap}.`
  const names = pilots.slice(0, MAX_NAMED).map((x) => x.product ?? 'a product')
  const more = pilots.length > MAX_NAMED ? ` and ${pilots.length - MAX_NAMED} more` : ''
  const perFamily = new Map<string, number>()
  for (const x of pilots) if (x.family) perFamily.set(x.family, (perFamily.get(x.family) ?? 0) + 1)
  const theirs = Math.max(0, ...perFamily.values()) > 1 ? 'pilots' : 'pilot'
  const first = ` It builds ${pilots.length === 1 ? 'one pilot' : `${pilots.length} pilots`} first (${names.join(', ')}${more}) `
  if (p.pilotRelease === 'automatic')
    return (
      first +
      'and does not wait for you: ' +
      (followers === 1
        ? `the other product follows as soon as its family’s ${theirs} ${theirs === 'pilot' ? 'is' : 'are'} built and checked, with ${cap}. `
        : `the other ${followers} products follow family by family, as soon as a family’s ${theirs} ` +
          `${theirs === 'pilot' ? 'is' : 'are'} built and checked, each with ${cap}. `) +
      'What the AI review finds in a pilot holds nothing back. A family waits for you only when a pilot did not end well, scores itself 30 of 100 or less, or is five times or more off a reference value. ' +
      `${p.budgetUsd ? 'After the start, only the budget holds the spending.' : 'The profile sets no budget, so after the start only you hold the spending.'}` +
      whyText(pilots)
    )
  const rest =
    followers === 1
      ? `the other product is built once you have looked at its family’s ${theirs} and released the family, with ${cap}.`
      : `the other ${followers} products are built family by family, once you have looked at a family’s ${theirs} ` +
        `and released it, each with ${cap}.`
  return `${first}and then waits for you: ${rest}${whyText(pilots)}`
}

/** What leaves the computer once the run starts, and for whom: said at the click that sends it, not only in the
 *  privacy notice. */
export function sentText(provider: string): string {
  return (
    ` What goes to ${provider}: for each product, the data delivered for it (never sales figures or private columns), the profile, the fixed rules and ` +
    'the knowledge that applies to it — for a product that follows its family’s pilots also how a released model ' +
    'of its family is built, unless “Learn from released models” is off. The AI then works on its model the way ' +
    'the chat does. The privacy notice in Settings says more.'
  )
}

/** Where the models the run creates are found (backend orchestration/filing.py). The folder is named
 *  after the portfolio when it is made and a person may rename it, so the sentence names no name. */
export const FILED_TEXT =
  ' The models it creates are filed in the portfolio’s folder on the Overview, in subfolders that follow its tree.'

/** The literature research the run does before its pilots: for which families, told what, at what cost. */
export function researchText(p: RunPreview): string {
  const r = p.research
  if (!r) return ''
  if (r.off) return ` The profile asks for literature ranges, but none is researched: ${r.off}`
  const go = r.families.filter((f) => !f.why)
  const left = r.families.filter((f) => f.why)
  const told = go
    .map((f) => {
      const a = f.asked
      return (
        `${a.product_kind}${a.sizes.length ? ` (${a.sizes.join(', ')})` : ''}, ${a.indicator}` +
        `${a.boundary ? `, ${a.boundary}` : ''}${a.country ? `, ${a.country}` : ''}`
      )
    })
    .join('; ')
  const leftOut = left.length
    ? ` Not researched: ${left.map((f) => `${f.family} (${f.why})`).join('; ')}.`
    : ''
  if (!go.length) return leftOut ? ` No family's literature range is researched.${leftOut}` : ''
  return (
    ` Before the pilots, it searches the web for the literature range of ` +
    `${go.length === 1 ? 'one family' : `${go.length} families`} — expected ${usd(r.estimateUsd.low)}–` +
    `${usd(r.estimateUsd.high)} in all, at most ${usd(r.capUsd)} each, counted in the budget. The search is told ` +
    `only this, never a brand or a product name: ${told}.${leftOut}`
  )
}

/** The selected products the run does not take (backend runs.py `why_left_out`). */
function leftOutText(p: RunPreview): string {
  const n = p.leftOut ?? 0
  if (!n) return ''
  return (
    ` ${n === 1 ? 'One selected product is' : `${n} selected products are`} left out: ` +
    `${n === 1 ? 'its' : 'their'} model is ready for review or accepted, a batch run that has not ended holds ` +
    `${n === 1 ? 'it' : 'them'}, or a person has to move ${n === 1 ? 'it' : 'them'} to another family first.`
  )
}

/** Each subject as a paragraph of its own (the dialog keeps the breaks): for a large list one run of text is unreadable. */
const paragraphs = (...parts: string[]): string =>
  parts
    .map((x) => x.trim())
    .filter(Boolean)
    .join('\n\n')

export function previewText(p: RunPreview, provider?: string): string {
  return paragraphs(
    moneyText(p, 'built'),
    leftOutText(p),
    pilotText(p),
    researchText(p),
    FILED_TEXT,
    provider ? sentText(provider) : ''
  )
}

/** What goes to the provider when a work order's targets go to an AI worker. */
export function workOrderSentText(provider: string): string {
  return (
    ` What goes to ${provider}: for each target an AI worker changes, its model, the data delivered for its ` +
    'product (never sales figures or private columns), the profile, the fixed rules, the knowledge that applies to it and the work order as written. The AI ' +
    'then works on the model the way the chat does. The privacy notice in Settings says more.'
  )
}

/** The confirmation before a work order's targets go to an AI worker: how many, with which model, which follow
 *  the plan for free, and the money as a batch run says it. */
export function workOrderText(p: WorkOrderPreview, provider?: string): string {
  const ai =
    p.products === 1
      ? `One target goes to an AI worker (${p.modelLabel}), which changes its model as the work order says.`
      : `${p.products} targets go to an AI worker (${p.modelLabel}), which changes each model as the work order says.`
  const planned = p.planned
    ? ` ${p.planned === 1 ? 'One target follows' : `${p.planned} targets follow`} the plan step by step, at no cost.`
    : ''
  const ending = p.ending
    ? ` ${p.ending === 1 ? 'One target ends' : `${p.ending} targets end`} at once: skipped, already as planned, ` +
      'waiting for your decision, or held by another run.'
    : ''
  return paragraphs(
    `${ai}${planned}${ending}`,
    moneyText(p, 'changed'),
    provider ? workOrderSentText(provider) : ''
  )
}

/** A product's cap as the sentence names it: the profile's, or the default where the profile sets none. */
const capText = (p: RunPreview): string =>
  p.capSource === 'default'
    ? `the default cap of ${usd(p.capUsd)} (the profile sets no cap)`
    : `its cap of ${usd(p.capUsd)}`

function moneyText(p: RunPreview, done: 'built' | 'changed'): string {
  const atOnce =
    p.workers === 1 ? `One product is ${done} at a time` : `Up to ${p.workers} products are ${done} at a time`
  const basis =
    p.requests > 0 && p.surchargeUsd > p.capUsd * 0.1 + 0.005
      ? `three requests as dear as the dearest so far, ${usd(p.dearestUsd)}`
      : 'a tenth of the cap, until runs of this portfolio have shown what a request costs'
  const inFlight = `${usd(p.surchargeUsd)} for requests still in flight when its cap trips (${basis})`
  // One product's turn can run more requests at once than three (research legs side by side) while the
  // others run fewer: the limit is the run's, so the margin holds for the run, not for each product.
  const shared =
    p.workers > 1
      ? `The run lets three requests per product being ${done} run at once, shared by all of them: one ` +
        'product can have more in flight and end further above its cap, while the others have fewer. '
      : ''
  if (!p.budgetUsd)
    return (
      `${atOnce}; each may spend up to ${capText(p)}, plus about ${inFlight}. ${shared}` +
      `The profile sets no budget for the run: ${p.products} products cost ${usd(p.products * p.capUsd)} if ` +
      `every one spends its whole cap, and each may end up to ${usd(p.workers * p.surchargeUsd)} above it with ` +
      `the requests it has in flight then, as long as no request costs more than ` +
      `${usd(p.surchargeUsd / LEGS_AT_ONCE)}.`
    )
  return (
    `${atOnce}; each may spend up to ${capText(p)}. The run’s budget is ${usd(p.budgetUsd)}. ` +
    `Each product being ${done} holds back another ${inFlight}, so the run starts no product the budget ` +
    `cannot hold. ${shared}At worst it ends ${usd(p.overrunUsd)} over its budget, as long as no request costs more ` +
    `than ${usd(p.surchargeUsd / LEGS_AT_ONCE)}; a dearer one raises what the products after it hold back.`
  )
}
