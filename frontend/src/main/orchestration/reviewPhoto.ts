/**
 * What the reviewer of a model is told when its builder had a photo of the product. The reviewer sees no photo, so
 * without this a pack read off it looks invented. And it sees no product data either, so a value taken from the photo
 * against them would pass unnoticed: they are handed over here, for this one comparison.
 *
 * The order of what counts is the builder's (ai/productPhoto.ts): the delivered data, then the photo, then everything
 * taken from other products — unless a person's work order asks for the photo's value.
 *
 * Text a model reads, so English, and tested on a model before it changed — with data that say nothing about the pack,
 * where what comes from the photo must stay no finding.
 */
import { productBlock } from './productBriefing'
import type { Briefing } from './runRecords'

/** What the builder had beside the photo: the product as delivered, and the words of a person's work order. */
export interface PhotoSeen {
  product: Briefing['product']
  order?: string
}

export function photoSection({ product, order }: PhotoSeen): string {
  return [
    "The builder also had the product's photo, which you do not see. What the builder took from it (source " +
      '"product photo") — the form of the pack, what is printed on it — needs no further proof: do not call it ' +
      'unsourced. A photo shows no mass, no exact material and nothing inside a closed pack: one of these given ' +
      'with the photo as its only source is a finding. A material printed on the pack or reasoned from the form ' +
      'and recorded as an assumption is none.',
    'The delivered data come before the photo, because a photo may show an older pack, another variety or another ' +
      'size. They follow for this one comparison; the builder had them, so do not review them or the rest of the ' +
      'model against them here:',
    ...productBlock(product),
    'Where the model takes something from the photo although these data state something that cannot be true beside ' +
      'it, that is a finding under "Should fix": quote both. It is none where the data say nothing about it, ' +
      'where both can be true (a paper bag in the data, a carton on the photo: bags inside a carton), or where ' +
      'other delivered data rule the stated value out (a glass bottle heavier than the whole pack).',
    ...(order
      ? [
          `A person's work order for this model reads: ${JSON.stringify(order)}. A value it names itself stands, also ` +
            'against the data.'
        ]
      : [])
  ].join('\n')
}
