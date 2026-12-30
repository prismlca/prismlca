/**
 * What "as sold" in a profile's functional unit means, said to the worker and to its reviewer in the same words.
 *
 * "1 piece as sold" was once read as one diaper pant out of a pack of 88: the model was sound in itself, its reviews
 * raised nothing, and every result per item and in the assortment was wrong by the count, because the core reads a
 * piece as the whole article (backend reference_check.py `per_piece`). A functional unit in other words
 * ("1 kg as sold, without packaging") is left as the person wrote it.
 *
 * Text a model reads, so English, and tested on a model before it changed — with an article of a single item that
 * reaches the shop in a carton of 24, which must stay one item.
 */
export function asSold(functionalUnit?: string): string {
  return /^\s*(1|one) (piece|unit|item|article|product|pack|package) as sold\s*\.?\s*$/i.test(
    functionalUnit ?? ''
  )
    ? '“As sold” means the whole article this product’s data describes: every item its content counts, with the ' +
        'packaging; a pack of 20 items is one piece.'
    : ''
}
