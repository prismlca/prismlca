/**
 * The largest bill-of-materials call a research_bom call may make, along the whole way its masses travel: the recipe
 * parsed and weighed, sixty parts weighed beside it, the research log entry built — and read back by the review
 * dossier. Every mass the call counted has to arrive. The entry is checked in as
 * backend/tests/fixtures/research_log/largest_bom_call.json, where test_bom_log_path.py takes the backend's half:
 * the research log cleans and stores it, and the health check lists it.
 */
import { readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { describe, expect, it } from 'vitest'
import { parseBomAnswer } from '../../bomAnswer'
import { weighBom, type LegOutcome } from '../../bomBalance'
import { knownPartsArg, MAX_KNOWN_PARTS } from '../../bomKnownParts'
import { parseRecipeAnswer } from '../../bomRecipe'
import { RECIPE_LINE_CAP, weighRecipe } from '../../recipeBalance'
import { RECIPE_SUBSTANCE_CAP } from '../../recipeSubstances'
import { MAX_COMPONENTS, itemCapFor } from '../../researchBom'
import { bomLogEntry } from './bomLogEntry'
import { healthBesideResearch, researchSection } from './reviewResearch'

const BACKEND = join(__dirname, '../../../../../../backend')
const FIXTURE = join(BACKEND, 'tests/fixtures/research_log/largest_bom_call.json')
const MAX_FINDINGS = Number(
  /^MAX_FINDINGS = (\d+)$/m.exec(
    readFileSync(join(BACKEND, 'src/prism_lca/engine/research_log.py'), 'utf8')
  )?.[1]
)

/** A note as long as the research legs write them — the derivation of a figure from a datasheet's dimensions. */
const derivation = (i: number): string =>
  `Derived from the datasheet's dimension table: 1.2 m x 0.04 m x 0.002 m sheet, 7850 kg/m3, ${i + 2} pieces per ` +
  'set; the drawing on page 3 gives the same thickness, the catalogue rounds the set to the next 0.1 kg.'

/** Twelve researched components of three entries each, the first twenty with another figure found beside them. */
function componentLegs(): LegOutcome[] {
  return Array.from({ length: MAX_COMPONENTS }, (_, c) => ({
    request: `assembly ${c + 1}`,
    leg: parseBomAnswer({
      items: Array.from({ length: 3 }, (_, k) => {
        const n = c * 3 + k
        return {
          component: `Assembly ${c + 1} part ${k + 1}, welded bracket with mounting plate`,
          material: 'hot-dip galvanised structural steel S235',
          mass_kg: Number((0.35 + n * 0.11).toFixed(2)),
          source_url: `https://www.maker-${c + 1}.example/downloads/datasheets/assembly-${c + 1}-part-${k + 1}.pdf`,
          source_class: 'industry',
          confidence: 'medium',
          version: 'Series 2024, EU market, 120 cm frame',
          note: derivation(n),
          ...(n < 20
            ? {
                alternatives: [
                  {
                    mass_kg: Number((0.4 + n * 0.11).toFixed(2)),
                    material: 'stainless steel 1.4301',
                    source_url: `https://shop.retailer.example/catalogue/item-${n + 1}`,
                    note: 'retailer listing of the stainless variant'
                  }
                ]
              }
            : {})
        }
      })
    })
  }))
}

/** The parts the assistant already had: the largest list known_parts takes. */
function knownParts(): LegOutcome[] {
  const outcomes = knownPartsArg(
    Array.from({ length: MAX_KNOWN_PARTS }, (_, i) => ({
      component: `Known part ${i + 1}, fastener set with washers and nuts`,
      material: 'zinc-plated steel 8.8',
      mass_kg: Number((0.05 + i * 0.03).toFixed(2)),
      source_url: `https://fasteners.example/products/set-${i + 1}`,
      note: `Weighed from the bill of materials of the assembly manual, page ${i + 4}.`
    }))
  )
  if (!Array.isArray(outcomes)) throw new Error(String(outcomes))
  return outcomes
}

/**
 * A recipe of thirty lines — water as the rest and twenty-nine trade forms of three constituents each. Split, it would
 * hand on sixty substances; within the cap, the trade forms with the smallest shares stay whole.
 */
function recipe(adjust: (lines: Array<Record<string, unknown>>) => void = () => {}) {
  const lines: Array<Record<string, unknown>> = [
    { name: 'Aqua', unit: '%', rest_to_total: true },
    ...Array.from({ length: RECIPE_LINE_CAP - 1 }, (_, i) => ({
      name: `Surfactant blend LX-${i + 1} (30 % active)`,
      amount: Number((0.8 + (i % 7) * 0.45 + i * 0.01).toFixed(2)),
      unit: '%',
      trade_form: {
        name: `Surfactant blend LX-${i + 1}`,
        source_url: `https://supplier-${i + 1}.example/sds/lx-${i + 1}.pdf`,
        constituents: [
          { name: `Sodium alkyl ether sulfate C${12 + i}`, pct: 30 },
          { name: 'water', pct: 69.5 },
          { name: `Preservative PX-${i + 1}`, pct: 0.5 }
        ]
      }
    }))
  ]
  adjust(lines)
  return weighRecipe(
    parseRecipeAnswer({
      formulation: {
        name: 'Floor cleaner concentrate',
        kind: 'product',
        source_url: 'https://maker.example/sds.pdf'
      },
      lines
    }),
    { of: 'floor cleaner concentrate', request: { mass_kg: 2 } }
  )
}

function largestCall() {
  const mix = recipe()
  const weighed = weighBom([...componentLegs(), ...knownParts()], {
    itemCap: itemCapFor(MAX_COMPONENTS, MAX_KNOWN_PARTS),
    recipe: mix
  })
  const entry = bomLogEntry(
    { product: 'cleaning trolley with concentrate', totalMassKg: 31 },
    {
      product: 'cleaning trolley with concentrate',
      ...weighed
    }
  )!
  return { mix, entry }
}

type Finding = { text: string; component?: string; mass_kg?: number; sources?: string[] }
const isCounted = (f: Finding): boolean => !!f.component && typeof f.mass_kg === 'number'

describe('the largest bill-of-materials call, from the recipe to the review dossier', () => {
  const { mix, entry } = largestCall()
  const findings = entry.findings as Finding[]
  const counted = findings.filter(isCounted)

  it('caps the recipe at its substances, keeping the trade forms with the smallest shares whole', () => {
    // Water of every split solution is one contribution each, one substance in the log.
    expect(new Set(mix.items.map((i) => i.component.trim().toLowerCase())).size).toBe(RECIPE_SUBSTANCE_CAP)
    const whole = mix.block.lines.filter((l) => l.trade_form && !l.trade_form.split)
    // Sixty substances split; each trade form kept whole takes two names and adds its own: twenty of them.
    expect(whole).toHaveLength(20)
    const shares = (ls: typeof whole): number[] => ls.map((l) => l.share_pct!)
    const split = mix.block.lines.filter((l) => l.trade_form?.split)
    expect(Math.max(...shares(whole))).toBeLessThanOrEqual(Math.min(...shares(split)))
    expect(whole[0].trade_form!.note).toMatch(/booked as dosed: split, the recipe would hand on more than 40/)
    expect(mix.notes.join(' ')).toMatch(
      /handed on as dosed — whole, with their full mass, not split into constituents/
    )
    // Whole or split, the recipe's kilograms are the mixture's.
    expect(mix.items.reduce((s, i) => s + i.mass_kg, 0)).toBeCloseTo(2, 4)
  })

  it('names a trade form it keeps whole as one, never merged with a substance split from another form', () => {
    // The smallest line doses the C13 sulfate as a 30 % solution, without naming the trade form; the next line splits
    // the pure C13 sulfate out of its own solution. Under the line's name, the whole solution would have merged with it.
    const mix = recipe((lines) => {
      const tf = lines[1].trade_form as { name?: string }
      delete tf.name
      lines[1].name = 'Sodium alkyl ether sulfate C13'
      ;(lines[1].trade_form as { constituents: Array<{ name: string }> }).constituents[0].name =
        'Sodium alkyl ether sulfate C13'
    })
    const whole = new Set(
      mix.block.lines.filter((l) => l.trade_form && !l.trade_form.split).map((l) => l.trade_form!.name)
    )
    expect(whole.has('Sodium alkyl ether sulfate C13')).toBe(false)
    for (const i of mix.items)
      if (i.component.toLowerCase() === 'sodium alkyl ether sulfate c13')
        expect(i.from_trade_form).toBeTruthy()
    expect(
      mix.items
        .filter((i) => !i.from_trade_form && i.component !== 'Aqua')
        .every((i) => i.component.endsWith(' (trade form)'))
    ).toBe(true)
    expect(new Set(mix.items.map((i) => i.component.trim().toLowerCase())).size).toBeLessThanOrEqual(
      RECIPE_SUBSTANCE_CAP
    )
  })

  it('logs every counted mass, before the other figures, within what the research log keeps', () => {
    expect(counted).toHaveLength(itemCapFor(MAX_COMPONENTS, MAX_KNOWN_PARTS) + RECIPE_SUBSTANCE_CAP)
    expect(findings.length).toBeLessThanOrEqual(MAX_FINDINGS)
    expect(findings.findIndex((f) => !isCounted(f))).toBe(counted.length)
    expect(findings.filter((f) => f.text.startsWith('Alternative figure for'))).toHaveLength(20)
  })

  it('is the entry the backend test cleans and reads', () => {
    // Regenerate after a deliberate change: PRISM_WRITE_FIXTURES=1 npx vitest run src/main/ai/tools/groups/bomLogPath.test.ts
    if (process.env.PRISM_WRITE_FIXTURES === '1')
      writeFileSync(FIXTURE, `${JSON.stringify(entry, null, 1)}\n`)
    expect(JSON.parse(readFileSync(FIXTURE, 'utf8'))).toEqual(JSON.parse(JSON.stringify(entry)))
  })

  it('reaches the review dossier whole, beside an earlier check and a full log of web research', () => {
    const earlier = {
      question: 'Bill of materials: cleaning trolley with concentrate',
      asked: '2026-11-14T18:00:00Z',
      findings: Array.from({ length: 25 }, (_, i) => ({
        text: `Earlier part ${i + 1} (steel): ${1 + i} kg`,
        sources: [`https://old.example/p${i}`],
        source_class: 'media',
        component: `Earlier part ${i + 1}`,
        mass_kg: 1 + i,
        note: derivation(i)
      })),
      bom_check: { summary: 'Checked against the given total of 30 kg: 29.5 kg' }
    }
    const web = Array.from({ length: 12 }, (_, q) => ({
      question: `Recycled content of the material of assembly ${q + 1} in Europe?`,
      asked: '2026-11-15T18:00:00Z',
      findings: Array.from({ length: 6 }, (_, k) => ({
        text: `Finding ${k + 1}: the European average recycled content of this steel grade is ${20 + k} %.`,
        sources: [`https://web.example/q${q}/f${k}`],
        source_class: 'industry',
        confidence: 'medium'
      }))
    }))
    const section = researchSection([...web, earlier, { ...entry, asked: '2026-11-16T18:00:00Z' }])
    const lines = section.split('\n')
    for (const f of counted)
      expect(
        lines.some(
          (l) => l.startsWith('- ') && l.includes(f.component!.slice(0, 40)) && l.includes(`${f.mass_kg} kg`)
        ),
        `${f.component}: ${f.mass_kg} kg`
      ).toBe(true)
    // The latest call is listed, not counted: the other figures fold first, then the earlier check's masses.
    expect(section).not.toContain('more lines not shown')
    expect(section).toContain('(+20 other figures found and not counted')
    expect(section).toContain('(+25 earlier part masses not listed: 25 media)')
    // Those the section counts, the health check beside it lists: it stays whole.
    const health = {
      findings: [{ code: 'bom_research_on_record', parts: 125, remarks: [], message: 'rows' }]
    }
    expect(healthBesideResearch(health, section)).toBe(health)
  })

  it('reaches the review dossier whole when a later call finds every part again', () => {
    // As test_bom_log_path.py has the research log store it: each part once, in the latest call's entry; the first
    // call keeps its check, another product's call stands between them.
    const bench = {
      question: 'Bill of materials: garden bench',
      asked: '2026-11-15T18:00:00Z',
      findings: Array.from({ length: 25 }, (_, i) => ({
        text: `Bench part ${i + 1} (steel): ${1 + i} kg`,
        sources: [`https://bench.example/p${i}`],
        source_class: 'media',
        component: `Bench part ${i + 1}`,
        mass_kg: 1 + i
      })),
      bom_check: { summary: 'Checked against the given total of 325 kg: 325 kg' }
    }
    const web = Array.from({ length: 12 }, (_, q) => ({
      question: `Recycled content of the material of assembly ${q + 1} in Europe?`,
      asked: '2026-11-15T18:00:00Z',
      findings: [{ text: `The European average is ${20 + q} %.`, sources: [`https://web.example/q${q}`] }]
    }))
    const section = researchSection([
      { ...entry, findings: [], asked: '2026-11-14T18:00:00Z' },
      bench,
      ...web,
      { ...entry, asked: '2026-11-16T18:00:00Z' }
    ])
    const lines = section.split('\n')
    for (const f of counted)
      expect(
        lines.some(
          (l) => l.startsWith('- ') && l.includes(f.component!.slice(0, 40)) && l.includes(`${f.mass_kg} kg`)
        ),
        `${f.component}: ${f.mass_kg} kg`
      ).toBe(true)
    expect(section).not.toContain('more lines not shown')
    expect(section).toContain('(+25 earlier part masses not listed: 25 media)')
  })
})
