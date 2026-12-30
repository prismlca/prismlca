/**
 * What a unit measures and how large it is, so that figures stated in two units can be brought together: g and kg,
 * g/l and kg/l, % and kg/kg. The core reads an assumption's units the same way (orchestration/assumption_range.py).
 */
const SCALES: Record<string, Record<string, number>> = {
  mass: { mg: 1e-6, g: 0.001, gr: 0.001, kg: 1.0, t: 1000.0, lb: 0.45359237, oz: 0.028349523125 },
  volume: { ml: 0.001, cl: 0.01, dl: 0.1, l: 1.0, ltr: 1.0, m3: 1000.0, 'm³': 1000.0 },
  area: { 'mm²': 1e-6, mm2: 1e-6, 'cm²': 0.0001, cm2: 0.0001, 'm²': 1.0, m2: 1.0, qm: 1.0 },
  length: { mm: 0.001, cm: 0.01, m: 1.0, km: 1000.0 },
  energy: { wh: 1e-3, kwh: 1, kj: 1 / 3600, mj: 1 / 3.6, gj: 1000 / 3.6 },
  share: { '': 1, '-': 1, '1': 1, share: 1, fraction: 1, dimensionless: 1, '%': 0.01 }
}

/** The words for those units, by the symbol each stands for. */
const WORDS: Record<string, string> = {
  mg: 'milligramm milligram milligrams',
  g: 'gramm gram grams gramme grammes',
  kg: 'kilogramm kilogram kilograms kilogramme kilogrammes kilo kilos',
  t: 'tonne tonnen tonnes',
  lb: 'pound pounds lbs',
  oz: 'ounce ounces',
  ml: 'milliliter milliliters millilitre millilitres',
  cl: 'zentiliter centiliter centiliters centilitre centilitres',
  dl: 'deziliter deciliter deciliters decilitre decilitres',
  l: 'liter liters litre litres',
  m3: 'kubikmeter',
  'cm²': 'quadratzentimeter',
  'm²': 'quadratmeter',
  mm: 'millimeter millimeters millimetre millimetres',
  cm: 'zentimeter centimeter centimeters centimetre centimetres',
  m: 'meter meters metre metres',
  km: 'kilometer kilometers kilometre kilometres'
}
for (const units of Object.values(SCALES))
  for (const [symbol, words] of Object.entries(WORDS))
    if (Object.hasOwn(units, symbol)) for (const w of words.split(' ')) units[w] = units[symbol]

export interface Scale {
  kind: string
  size: number
}

const single = (u: string): Scale | null => {
  const kind = Object.keys(SCALES).find((k) => Object.hasOwn(SCALES[k], u))
  return kind ? { kind, size: SCALES[kind][u] } : null
}

/** A unit nobody knows measures itself; what is counted ("kg/piece") says per what, not how much. */
export function scaleOf(unit: unknown): Scale {
  const text = (typeof unit === 'string' ? unit : '').trim().toLowerCase()
  const [over, under, more] = text.split('/').map((p) => p.trim())
  if (under === undefined || more !== undefined || !over) return single(text) ?? { kind: text, size: 1 }
  const a = single(over) ?? { kind: over, size: 1 }
  const b = single(under)
  if (!b) return a
  return { kind: a.kind === b.kind ? 'share' : `${a.kind}/${b.kind}`, size: a.size / b.size }
}
