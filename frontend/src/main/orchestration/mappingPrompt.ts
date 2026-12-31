/**
 * The column mapping proposed by a model, on request — for lists whose headers the backend's own
 * proposal cannot read (another language, house abbreviations). The backend reads the data first and
 * only matches English field names; this is the step after that, never instead of it, and its answer
 * is a proposal like the other: it lands in the mapping table and a person confirms it.
 *
 * The answer is cleaned here to what the mapping can hold — known fields, units of the right kind, one
 * column per field — so a confused reply shows up as columns left open, not as an import error.
 */
import { collectText, type CostSample } from '../ai/stream'
import {
  AREA_UNITS,
  EXTRA_FIELD,
  IGNORE_FIELD,
  LENGTH_UNITS,
  MASS_UNITS,
  MAX_CATEGORY_LEVELS,
  PHOTO_FIELD,
  PRODUCT_FIELDS,
  VOLUME_UNITS,
  type MappingAdvice,
  type MappingColumnSample,
  type MappingColumnSpec,
  unitKey
} from '../../shared/orchestration'
import { parseJsonReply } from './classifyPrompt'

const unitsSaid = (units: readonly string[]): string =>
  `unit: one of ${units.join(', ')}, when the header or the values say it`

/** What the model is told about a field of each kind beyond its label. */
const HINT: Record<string, string> = {
  mass: ` (${unitsSaid(MASS_UNITS)})`,
  volume: ` (${unitsSaid(VOLUME_UNITS)})`,
  area:
    ` (what one product holds when it is sold by area: 2.5 m² of floor tiles; not the size of one piece,` +
    ` which is a dimension; ${unitsSaid(AREA_UNITS)})`,
  length:
    ` (what one product holds when it is sold by length: 30 m of foil; not the width, height or thickness` +
    ` of one piece, which are dimensions; ${unitsSaid(LENGTH_UNITS)})`,
  count:
    ` (what one product holds, counted: 20 wash loads, 10 rolls; not how many products a case holds;` +
    ` unit: what is counted, as the list writes it, e.g. Wl, St, rolls; when the header says it)`,
  content: ` (a column whose values mix kinds, each with its own unit: 300 ml, 100 g, 20 Wl, 30 m; no unit)`,
  category: ` (level: 1 for the top level, 2 for the one below, …; several columns may be categories)`
}

const FIELD_LINES = PRODUCT_FIELDS.map((f) => `- ${f.id}: ${f.label}${HINT[f.kind] ?? ''}`)

export const SYSTEM_MAPPING = [
  'You map the columns of a product list to the product fields of an LCA tool. You get each column',
  'header with a few of its values. Headers may be in any language or abbreviated; read the values too.',
  '',
  'Fields:',
  ...FIELD_LINES,
  `- ${PHOTO_FIELD}: the web address of the product's photo, an image file; not the link to its page`,
  `- ${EXTRA_FIELD}: a column worth keeping that fits no field (a price group, a season)`,
  `- ${IGNORE_FIELD}: a column the products do not need (an internal flag, an empty column)`,
  '',
  'Some lists keep the unit in a column of its own: bare numbers in one column (250, 100, 1), the unit of each',
  'row in another (ml, g, Liter). Then give the number column its field, "content" when the units mix kinds,',
  `with "unit_column": the header of the column that holds the units, and no "unit"; map that column to ${EXTRA_FIELD}.`,
  'Several number columns can name the same one (net and gross weight). A column that says how the product is',
  'sold or packed (Stück, Karton, Palette), or the unit a price is for, holds no units of a content.',
  '',
  'Map each field to at most one column, except category. When you are not sure what a column holds,',
  `use ${EXTRA_FIELD}: a wrong field is worse than an extra one.`,
  'Also name the key: the field or fields that identify a product across deliveries — the article',
  'number or the GTIN when the list has one, otherwise name, brand and a size field together.',
  '',
  'Reply as JSON only:',
  '{"columns":{"<header>":{"field":"<field>","unit":"<unit>","unit_column":"<header>","level":<n>}},"key":["<field>"]}'
].join('\n')

export function mappingMessage(columns: MappingColumnSample[]): string {
  return JSON.stringify(
    { columns: columns.map((c) => ({ header: c.key, values: c.examples.slice(0, 5) })) },
    null,
    1
  )
}

const KNOWN = new Map<string, (typeof PRODUCT_FIELDS)[number]>(PRODUCT_FIELDS.map((f) => [f.id, f]))
const UNITS: Record<string, readonly string[]> = {
  mass: MASS_UNITS,
  volume: VOLUME_UNITS,
  area: AREA_UNITS,
  length: LENGTH_UNITS
}
/** The words for each unit, as the backend reads them (orchestration/normalize.py SPELLED_UNITS). */
const SPELLED_UNITS: Record<string, string[]> = {
  mg: ['milligramm', 'milligram', 'milligrams'],
  g: ['gramm', 'gram', 'grams', 'gramme', 'grammes'],
  kg: ['kilogramm', 'kilogram', 'kilograms', 'kilogramme', 'kilogrammes', 'kilo', 'kilos'],
  t: ['tonne', 'tonnen', 'tonnes'],
  lb: ['pound', 'pounds', 'lbs'],
  oz: ['ounce', 'ounces'],
  ml: ['milliliter', 'milliliters', 'millilitre', 'millilitres'],
  cl: ['zentiliter', 'centiliter', 'centiliters', 'centilitre', 'centilitres'],
  dl: ['deziliter', 'deciliter', 'deciliters', 'decilitre', 'decilitres'],
  l: ['liter', 'liters', 'litre', 'litres'],
  m3: ['kubikmeter'],
  'cm²': ['quadratzentimeter'],
  'm²': ['quadratmeter'],
  mm: ['millimeter', 'millimeters', 'millimetre', 'millimetres'],
  cm: ['zentimeter', 'centimeter', 'centimeters', 'centimetre', 'centimetres'],
  m: ['meter', 'meters', 'metre', 'metres'],
  km: ['kilometer', 'kilometers', 'kilometre', 'kilometres']
}
/** Every other way a reply may write a unit → the spelling the mapping keeps. */
export const SPELLING: Record<string, string> = {
  ...Object.fromEntries(
    Object.entries(SPELLED_UNITS).flatMap(([unit, words]) => words.map((w) => [w, unit]))
  ),
  gr: 'g',
  ltr: 'l',
  'm³': 'm3',
  mm2: 'mm²',
  cm2: 'cm²',
  m2: 'm²',
  qm: 'm²'
}
/** Every spelling of a mass, volume, area or length the backend reads, which a count's unit therefore cannot be. */
const MEASURED = new Set<string>([
  ...MASS_UNITS,
  ...VOLUME_UNITS,
  ...AREA_UNITS,
  ...LENGTH_UNITS,
  ...Object.keys(SPELLING)
])
const MAX_COUNT_UNIT = 24

/** The unit a reply gives a field, where it fits the field: one of the kind's units, or for a count any
 *  short name of what is counted, kept as written. */
function unitFor(kind: string, raw: unknown): string | undefined {
  const unit = typeof raw === 'string' ? raw.trim() : ''
  const key = unitKey(unit)
  if (kind === 'count') {
    return unit && unit.length <= MAX_COUNT_UNIT && !MEASURED.has(key) ? unit : undefined
  }
  const units = UNITS[kind]
  const spelt = SPELLING[key] ?? key
  return units && units.includes(spelt) ? spelt : undefined
}

/** The reply as a mapping the table can show: unknown headers and fields dropped, a field claimed by a
 *  second column demoted to an extra field, units only where they fit, a unit column only where it is a column of
 *  the list that feeds no field, key parts only if mapped. */
export function adviceFrom(reply: string, columns: MappingColumnSample[]): MappingAdvice {
  const parsed = parseJsonReply<{ columns?: Record<string, unknown>; key?: unknown }>(reply)
  if (!parsed || typeof parsed.columns !== 'object' || !parsed.columns) {
    return { columns: {}, key: [], error: 'The model did not answer with a mapping.' }
  }
  const headers = new Set(columns.map((c) => c.key))
  const out: Record<string, MappingColumnSpec> = {}
  const taken = new Set<string>()
  let photo = false
  for (const [header, raw] of Object.entries(parsed.columns)) {
    if (!headers.has(header) || !raw || typeof raw !== 'object') continue
    const spec = raw as { field?: unknown; unit?: unknown; unit_column?: unknown; level?: unknown }
    const field = typeof spec.field === 'string' ? spec.field : ''
    if (field === EXTRA_FIELD || field === IGNORE_FIELD) {
      out[header] = { field }
      continue
    }
    if (field === PHOTO_FIELD) {
      out[header] = { field: photo ? EXTRA_FIELD : PHOTO_FIELD }
      photo = true
      continue
    }
    const known = KNOWN.get(field)
    if (!known) continue
    if (known.kind === 'category') {
      const level = Number(spec.level)
      out[header] = {
        field,
        level: Number.isInteger(level) && level >= 1 && level <= MAX_CATEGORY_LEVELS ? level : 1
      }
      continue
    }
    if (taken.has(field)) {
      out[header] = { field: EXTRA_FIELD }
      continue
    }
    taken.add(field)
    // The rows' own units win over one for all: where the reply gives both, the one unit is the likelier slip.
    const source =
      known.kind in UNITS || known.kind === 'count' || known.kind === 'content' ? spec.unit_column : ''
    if (typeof source === 'string' && headers.has(source) && source !== header) {
      out[header] = { field, unit_column: source }
      continue
    }
    const unit = unitFor(known.kind, spec.unit)
    out[header] = unit ? { field, unit } : { field }
  }
  for (const [header, spec] of Object.entries(out)) {
    const holds = spec.unit_column ? (out[spec.unit_column]?.field ?? EXTRA_FIELD) : EXTRA_FIELD
    if (holds !== EXTRA_FIELD && holds !== IGNORE_FIELD) out[header] = { field: spec.field }
  }
  const key = Array.isArray(parsed.key)
    ? parsed.key.filter((k): k is string => typeof k === 'string' && taken.has(k))
    : []
  return { columns: out, key }
}

export async function adviseMapping(
  columns: MappingColumnSample[],
  opts: { model: string; signal?: AbortSignal; onCost?: (model: string, sample: CostSample) => void }
): Promise<MappingAdvice> {
  const reply = await collectText({
    model: opts.model,
    signal: opts.signal,
    onCost: opts.onCost,
    messages: [
      { role: 'system', content: SYSTEM_MAPPING },
      { role: 'user', content: mappingMessage(columns) }
    ]
  })
  return adviceFrom(reply, columns)
}
