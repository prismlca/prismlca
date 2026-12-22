/**
 * The family check of a worker's briefing: what it compares its product with — the family's other products and the
 * portfolio's other families (backend family_report.py `check_of`) — and when it reports the product in the wrong
 * family instead of building it (wrongFamily.ts). Asked first, since a model built from the wrong family's template
 * helps nobody. The family's path cannot answer it: the product hangs below its own category, whatever its family.
 */

export interface FamilyCheck {
  family: string
  /** Some of the family's other products by name, those with a model first. */
  members: string[]
  /** How many other products the family has. */
  member_count: number
  /** Families that other products of this product's own category were filed in. */
  near: string[]
  /** The portfolio's other families, the largest first, as many as fit beside `near`. */
  families: string[]
  /** Families not listed. */
  more: number
}

/** A product name is delivered data: shown whole up to a length that cannot carry a page of text. */
const NAME_MAX = 80

/** Names come from the portfolio's import: no angle bracket of theirs can close this block or open another. */
const plain = (name: string): string => name.replace(/</g, '‹').replace(/>/g, '›')

const names = (list: string[]): string =>
  list.map((n) => plain(n.length > NAME_MAX ? `${n.slice(0, NAME_MAX - 1)}…` : n)).join(', ')

function membersLine(c: FamilyCheck): string {
  const n = c.member_count
  if (!n)
    return `This product was sorted into the family “${plain(c.family)}”, the only product in it so far.`
  const rest = n - c.members.length
  return (
    `This product was sorted into the family “${plain(c.family)}”, with ${n.toLocaleString('en')} other ` +
    `product${n === 1 ? '' : 's'}: ${names(c.members)}${rest > 0 ? `, and ${rest.toLocaleString('en')} more` : ''}.`
  )
}

function familiesLine(c: FamilyCheck): string {
  const parts: string[] = []
  if (c.near.length) parts.push(`${c.near.map(plain).join(', ')} (filed under this product's own category)`)
  const rest = [c.families.map(plain).join(', '), c.more ? `${c.more.toLocaleString('en')} more` : ''].filter(
    Boolean
  )
  if (rest.length) parts.push(rest.join(', and '))
  return parts.length
    ? `The portfolio's other families: ${parts.join('; ')}.`
    : 'The portfolio has no other family.'
}

export function familyCheckBlock(c: FamilyCheck): string[] {
  return [
    '<family_check>',
    membersLine(c),
    familiesLine(c),
    "Before anything else, check that the product is of this family's kind: would a person sorting this",
    `portfolio ${c.member_count ? 'put it with those products' : 'file it under that name'}? The path of <family> is no evidence for it: it is`,
    "the product's own category, with the family below it. If the product plainly belongs to another of the",
    "portfolio's families, or to none of them, call orchestration wrong_family with that family and the reason,",
    'and build nothing: the run deletes this model and stops the product until a person has moved it. Another',
    "size, scent, strength or pack of the family's kind is no reason: build those here.",
    '</family_check>'
  ]
}
