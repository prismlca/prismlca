import { describe, expect, it } from 'vitest'
import type { ToolCtx } from '../context'
import type { BomItem, BomLeg } from '../../bomAnswer'
import { weighBom } from '../../bomBalance'
import { bomLogEntry } from './bomLogEntry'
import { healthBesideResearch, researchSection, sourceId } from './reviewResearch'
import { reviewTools } from './review'

const leg = (l: Partial<BomLeg>): BomLeg => ({
  items: [],
  unresolved: [],
  product_masses: [],
  versions_seen: [],
  ...l
})
const item = (component: string, mass_kg: number, more: Partial<BomItem> = {}): BomItem => ({
  component,
  material: '',
  mass_kg,
  ...more
})

const EAN459 = 'EAN 5400431601459'
const EAN480 = 'EAN 5400431601480'

/** The shelf rack (T4): the answer as research_bom returns it, logged as research.ts logs it. */
function t4Entry(asked = '2026-11-15T20:00:00Z', context = 'Avasco Atlas 176 x 90 x 40 cm, 5 boards') {
  const result = weighBom([
    { request: 'steel', leg: leg({ unresolved: [{ component: 'steel', reason: 'no_mass' }] }) },
    {
      request: 'boards',
      leg: leg({
        items: [
          item('5 Holzböden (HDF, 5 mm)', 7.65, {
            count: 5,
            mass_each_kg: 1.53,
            version: EAN459,
            source_url: 'https://www.praxis.nl/a/stellingkast-atlas/10119671',
            source_class: 'industry',
            confidence: 'medium',
            note: '0.9 × 0.4 × 0.005 m × 850 kg/m³ = 1.53 kg per board'
          })
        ]
      })
    },
    {
      request: 'total',
      leg: leg({
        product_masses: [
          {
            mass_kg: 13,
            basis: 'net',
            version: EAN480,
            source_url: 'https://www.praxis.nl/a/stellingkast-atlas/10322182'
          },
          {
            mass_kg: 24,
            basis: 'unknown',
            version: 'Atlas 175 HDF4',
            source_url: 'https://www.buchmann.ch/atlas-175'
          }
        ]
      })
    }
  ])
  return { ...bomLogEntry({ product: 'Schwerlastregal Atlas', context }, result)!, asked }
}

const web = (question: string, findings: Array<Record<string, unknown>>, asked = '2026-11-15T21:00:00Z') => ({
  question,
  findings,
  asked
})
const finding = (text: string, source_class?: string, confidence?: string, url = 'https://e.org/p') => ({
  text,
  sources: [url],
  ...(source_class ? { source_class } : {}),
  ...(confidence ? { confidence } : {})
})

describe('the dossier’s research on record', () => {
  it('shows the bill-of-materials check with every total, the versions and the part with its derivation', () => {
    const text = researchSection([t4Entry()])
    expect(text).toMatch(/^RESEARCH ON RECORD FOR THIS MODEL/)
    expect(text).toContain('BILL OF MATERIALS: Schwerlastregal Atlas')
    expect(text).toContain('Check of 2026-11-15:')
    expect(text).toContain('Given to the research: Avasco Atlas 176 x 90 x 40 cm, 5 boards')
    expect(text).toContain('Left open: steel (no_mass)')
    expect(text).toContain(
      `Whole-product masses found (they differ): 13 kg net, ${EAN480} — praxis.nl/10322182; ` +
        '24 kg scope not stated, Atlas 175 HDF4 — buchmann.ch/atlas-175'
    )
    // One line per version, so a part is never read as belonging to the version named next to it.
    expect(text).toContain(
      'Versions: the figures rest on DIFFERENT versions of the product:\n' +
        `    - ${EAN459}: 5 Holzböden (HDF, 5 mm)\n` +
        `    - ${EAN480}: whole product (13 kg)\n`
    )
    // Two articles of one retailer are two sources.
    expect(text).toContain(
      '- 5 Holzböden (HDF, 5 mm) (5 pieces): 7.65 kg (version: EAN 5400431601459) [industry/medium] Note: 0.9 × 0.4 × 0.005 m × 850 kg/m³ = ' +
        '1.53 kg per board — praxis.nl/10119671'
    )
  })

  it('names a recipe that does not close as not settled, with its gap and what it lacks', () => {
    const entry = (recipe: Record<string, unknown>) => ({
      question: 'Bill of materials: liquid soap refill',
      findings: [],
      asked: '2026-11-15T21:00:00Z',
      bom_check: { summary: 'checked', recipe }
    })
    const open = researchSection([
      entry({
        of: 'liquid soap',
        formulation: 'MP-01',
        kind: 'frame',
        closes: false,
        gap_pct: 8.88,
        gap_kg: 0.045288,
        mass_kg: 0.51,
        mass_source: 'given',
        missing_ingredients: ['Glyceryl Oleate', 'Betaine']
      })
    ])
    expect(open).toContain(
      'Recipe of liquid soap ("MP-01", a frame formulation): does NOT close (8.88 %, 0.045288 kg unaccounted) — not ' +
        'settled; lacks ingredients known from the product: Glyceryl Oleate, Betaine; scaled to 0.51 kg (given)'
    )
    const unchecked = researchSection([
      entry({ of: 'concrete', closes: null, note: 'parts by weight have no total of their own' })
    ])
    expect(unchecked).toContain(
      'Recipe of concrete: closure not checked (parts by weight have no total of their own) — not settled; shares only, no kg'
    )
  })

  it('keeps every check as history: the latest whole, earlier ones a line with what they were given', () => {
    const text = researchSection([
      t4Entry('2026-11-14T10:00:00Z', 'Atlas, 4 mm boards'),
      { ...t4Entry('2026-11-15T10:00:00Z'), findings: [] }
    ])
    expect(text).toContain('Check of 2026-11-15:')
    expect(text).toMatch(/Earlier check of 2026-11-14: .* Given: Atlas, 4 mm boards/)
    expect(text).toContain('Part masses found (asked 2026-11-14):')
    expect(text.match(/Whole-product masses found/g)).toHaveLength(1)
  })

  it('keeps the totals an earlier check found when a later check of one part found none', () => {
    const partOnly = {
      ...bomLogEntry(
        { product: 'Schwerlastregal Atlas', context: 'frame only' },
        weighBom([
          {
            request: 'steel',
            leg: leg({ items: [item('steel frame', 5.8, { source_url: 'https://e.org/frame' })] })
          }
        ])
      )!,
      asked: '2026-11-16T19:00:00Z'
    }
    const text = researchSection([t4Entry(), partOnly])
    expect(text).toContain('Check of 2026-11-16:')
    expect(text).toMatch(
      /Earlier check of 2026-11-15: .* Whole-product masses it found: 13 kg net, EAN 5400431601480 — praxis\.nl\/10322182; 24 kg scope not stated/
    )
  })

  it('keeps one question asked for two products apart, each finding with its own context', () => {
    const text = researchSection([
      { ...web('Dose per wash?', [finding('2.3 g', 'official', 'high')]), context: 'liquid soap' },
      { ...web('Dose per wash?', [finding('0.6 g', 'media', 'low')]), context: 'foam soap' }
    ])
    const blocks = text.split('Q (').slice(1)
    expect(blocks).toHaveLength(2)
    expect(blocks[0]).toMatch(/Given: liquid soap\n- 2\.3 g/)
    expect(blocks[1]).toMatch(/Given: foam soap\n- 0\.6 g/)
  })

  it('names the version a part mass belongs to', () => {
    const text = researchSection([t4Entry()])
    expect(text).toContain('- 5 Holzböden (HDF, 5 mm) (5 pieces): 7.65 kg (version: EAN 5400431601459)')
  })

  it('marks a source the search did not return, and puts the look-ups on one line each', () => {
    const text = researchSection([
      web('Soap per hand wash?', [
        { ...finding('2.3 g per wash', 'official', 'high'), cited_by_search: false }
      ]),
      {
        question: 'Eurostat end-of-life statistics: env_wasmun DE 2024',
        findings: [finding('18 values … 6 of 18 values are NOT final — flagged "i". Source: Eurostat')]
      },
      {
        question: 'Road distance Ieper → Karlsruhe',
        findings: [
          {
            text: '512.4 km (shortest route). Method road v2026. Routing © openrouteservice.org',
            sources: [],
            confidence_note: 'route not checked for ferry or shuttle-train crossings'
          }
        ]
      }
    ])
    expect(text).toContain(
      '- 2.3 g per wash [official/high] — e.org/p (source not returned by the search engine)'
    )
    expect(text).toContain('- Eurostat env_wasmun DE 2024 — NOT all values final')
    expect(text).toContain(
      '- Road distance Ieper → Karlsruhe: 512.4 km (shortest route) (route not checked for ferry or shuttle-train crossings)'
    )
    // Look-ups after the research, the bill of materials before it.
    expect(text.indexOf('WEB RESEARCH:')).toBeLessThan(text.indexOf('LOOK-UPS'))
  })

  it('shows the strongest sources first and counts what it leaves out, by class', () => {
    const long = (i: number, klass: string, conf: string) =>
      finding(`${klass} finding ${i}: ${'a fairly long sentence about a figure. '.repeat(6)}`, klass, conf)
    const questions = Array.from({ length: 6 }, (_, q) =>
      web(`question ${q}?`, [
        ...Array.from({ length: 6 }, (_, i) => long(i, 'community', 'low')),
        ...Array.from({ length: 6 }, (_, i) => long(i, 'media', 'medium')),
        long(0, 'official', 'high')
      ])
    )
    const text = researchSection(questions)
    expect(text.length).toBeLessThanOrEqual(14_900)
    for (let q = 0; q < 6; q++) expect(text).toContain(`question ${q}?`)
    // The official finding, logged last, is the one shown first.
    const first = text.split('Q (2026-11-15): question 0?\n')[1].split('\n')[0]
    expect(first).toMatch(/^- official finding 0/)
    expect(text).toMatch(/\(\+\d+ more: (\d+ media, )?\d+ community\)/)
    // Texts of single findings are never cut.
    expect(text).toContain(long(0, 'official', 'high').text)
  })

  it('folds the oldest questions into one line when even the questions do not fit', () => {
    const many = Array.from({ length: 80 }, (_, q) =>
      web(
        `question ${q}: ${'what is the typical figure for this material in this market '.repeat(3)}?`,
        [finding('x', 'media', 'low')],
        `2026-11-${String(16 + (q % 5)).padStart(2, '0')}T19:00:00Z`
      )
    )
    const text = researchSection([t4Entry(), ...many])
    expect(text.length).toBeLessThanOrEqual(14_900)
    expect(text).toMatch(/- \d+ earlier questions not shown \(asked 2026-11-16 – 2026-11-(1[6-9]|20)\)/)
    expect(text).toContain('question 79:')
    // The bill-of-materials check is never the part that goes.
    expect(text).toContain('Whole-product masses found')
  })

  it('is empty when nothing was researched', () => {
    expect(researchSection([])).toBe('')
    expect(researchSection(null)).toBe('')
    expect(researchSection({ error: 'x' })).toBe('')
  })

  it('says the mass of a part whose text the log cut before it', () => {
    // The log keeps 400 characters of a text; a long material description pushes the mass off its end.
    const long = `frame (${'steel tube, EN 10219 S235JRH, '.repeat(14)}`.slice(0, 400)
    const text = researchSection([
      {
        question: 'Bill of materials: wheelbarrow',
        asked: '2026-11-14T18:00:00Z',
        findings: [
          { text: long, sources: ['https://maker.example/frame'], component: 'frame', mass_kg: 6 },
          { text: 'tray (steel sheet): 11 kg', sources: [], component: 'tray', mass_kg: 11 },
          {
            text: 'wheel: 2.5 kg — contains axle, listed separately, so not a mass to book whole',
            sources: []
          }
        ]
      }
    ])
    expect(text).toContain(`${long} …: 6 kg — maker.example/frame`)
    expect(text).toContain('- tray (steel sheet): 11 kg\n')
    expect(text).not.toContain('11 kg …')
    expect(text).toMatch(/so not a mass to book whole$/)
  })

  it('marks a part counted without a source on its row and in its check', () => {
    const entry = bomLogEntry(
      { product: 'rack' },
      {
        ...weighBom([
          { request: 'frame', leg: leg({ items: [item('frame', 9, { source_url: 'https://e.org/f' })] }) },
          { request: 'shelves', leg: leg({ items: [item('shelves', 4)] }) }
        ]),
        unsourced: ['shelves']
      }
    )
    const text = researchSection([{ ...entry, asked: '2026-11-15T20:00:00Z' }])
    expect(text).toContain('  Counted with NO SOURCE: shelves\n')
    expect(text).toMatch(/^- shelves: 4 kg — NO SOURCE$/m)
    expect(text).toMatch(/- frame: 9 kg — e\.org\/f\n/)
    const merged = researchSection([
      {
        question: 'Bill of materials: soap',
        asked: '2026-11-15T20:00:00Z',
        findings: [
          {
            text: 'water (91.9 %): 0.4595 kg',
            sources: ['https://s.example/sles'],
            unsourced_kg: 0.35,
            component: 'water',
            mass_kg: 0.4595
          }
        ]
      }
    ])
    expect(merged).toMatch(
      /^- water \(91\.9 %\): 0\.4595 kg — s\.example\/sles — NO SOURCE for 0\.35 kg of it$/m
    )
  })

  it('tells two pages of one host apart', () => {
    expect(sourceId('https://www.praxis.nl/meubels/stellingkast/10119671')).toBe('praxis.nl/10119671')
    expect(sourceId('https://example.org/')).toBe('example.org')
    expect(sourceId('not a url')).toBe('not a url')
  })
})

describe('a figure check on record', () => {
  it('stands beside its finding, so a contradicted figure does not reach the reviewer as a plain fact', () => {
    const text = researchSection([
      web('Textiles reused or recycled?', [
        {
          ...finding('Over 90 % of collected textiles are reused or recycled', 'industry', 'low'),
          check: {
            status: 'differs',
            value: '88',
            unit: '%',
            refers_to: 'collected textiles, Germany, 2023',
            source: 'https://www.bmuv.de/faq-textilien'
          }
        },
        { ...finding('Collection rate 45 %', 'media', 'low'), check: { status: 'not_found' } },
        { ...finding('Reuse 62 %', 'official', 'high'), check: { status: 'not_checked' } }
      ])
    ])
    expect(text).toContain(
      '[checked: differs, 88 % (collected textiles, Germany, 2023) — bmuv.de/faq-textilien]'
    )
    expect(text).toContain('Collection rate 45 % [media/low] — e.org/p [checked: no other source found]')
    expect(text).not.toMatch(/Reuse 62 %[^\n]*checked/)
  })
})

describe('the dossier review_model hands over', () => {
  const reviewOnce = async (research: () => unknown) => {
    let dossier = ''
    await reviewTools[0].run({ database: `m-${Math.random()}` }, {
      api: async (method: string, path: string) => {
        if (method === 'GET' && path.startsWith('/api/v1/provenance/research')) return research()
        throw new Error('not in this test')
      },
      ui: async () => ({}),
      review: async (o: { dossier: string }) => {
        dossier = o.dossier
        return { text: 'nothing', outcome: 'ok' as const, reasoning_chars: 0, attempts: 1, ms: 1 }
      }
    } as unknown as ToolCtx)
    return dossier
  }

  it('carries the research on record', async () => {
    const dossier = await reviewOnce(() => [t4Entry()])
    expect(dossier).toContain('RESEARCH ON RECORD FOR THIS MODEL')
    expect(dossier).toContain('24 kg scope not stated')
  })

  it('names a log it could not read as a gap', async () => {
    const dossier = await reviewOnce(() => {
      throw new Error('backend gone')
    })
    expect(dossier).not.toContain('RESEARCH ON RECORD')
    expect(dossier).toMatch(
      /GAPS IN THIS DOSSIER: .*research on record: could not be collected \(backend gone\)/
    )
  })
})

describe('the part masses of a long bill of materials', () => {
  /** One call's log entry: parts with a derivation, every third with another figure found beside it. */
  const call = (label: string, parts: number, asked: string) => ({
    question: 'Bill of materials: trolley',
    asked,
    bom_check: { summary: `${label} check` },
    findings: [
      ...Array.from({ length: parts }, (_, i) => ({
        text: `${label} part ${i + 1} (galvanised steel): ${i + 1} kg`,
        sources: [`https://maker.example/${label}/sheet-${i + 1}.pdf`],
        source_class: 'industry',
        confidence: 'medium',
        component: `${label} part ${i + 1}`,
        mass_kg: i + 1,
        version: 'Series 2024, EU',
        note: `From the datasheet's dimension table: ${i + 1} kg for the set of two, the drawing gives the same.`,
        ...(i % 3 === 0 ? { alternatives_kg: [i + 1.5] } : {})
      })),
      ...Array.from({ length: Math.ceil(parts / 3) }, (_, k) => ({
        text: `Alternative figure for "${label} part ${3 * k + 1}": ${3 * k + 2.5} kg — not counted`,
        sources: [`https://shop.example/${label}/${k}`]
      }))
    ]
  })
  const masses = (section: string, label: string): string[] =>
    section.split('\n').filter((l) => l.startsWith(`- ${label} part `))

  it('folds the other figures, then shortens the earlier check, before the latest one gives up a line', () => {
    for (const parts of [5, 20, 40, 60, 80, 100]) {
      const section = researchSection([
        call('older', 30, '2026-11-14T18:00:00Z'),
        call('latest', parts, '2026-11-15T18:00:00Z')
      ])
      const latest = masses(section, 'latest')
      const older = masses(section, 'older')
      // Every mass of the latest call is listed, whatever its size.
      expect(latest, `${parts} parts`).toHaveLength(parts)
      const whole = (l: string): boolean => l.includes(' Note: ')
      // Alternatives as lines only while every mass is whole; the latest call shortened only after the earlier one.
      if (section.includes('- Alternative figure for')) expect([...older, ...latest].every(whole)).toBe(true)
      if (!latest.every(whole)) expect(older.some(whole)).toBe(false)
      if (section.includes('earlier part masses not listed')) expect(older).toHaveLength(0)
      // Folded, the other figures are counted, and each part's line still names them.
      if (!section.includes('- Alternative figure for')) {
        expect(section).toContain('other figures found and not counted')
        if (latest.every((l) => l.includes(' — maker.example/')))
          expect(latest[0]).toContain('(alternatives found: 1.5 kg)')
      }
    }
  })

  it('keeps the source and the judgement on a short line, and the mass on a long one', () => {
    const latest = call('latest', 100, '2026-11-15T18:00:00Z')
    latest.findings[1] = {
      ...latest.findings[1],
      text: `latest part 2 (${'zinc-nickel plated fine-grained steel, '.repeat(4)}): 2 kg`
    }
    const section = researchSection([latest])
    const lines = masses(section, 'latest')
    expect(lines[1]).toMatch(/^- latest part 2 \(zinc-nickel[^\n]*…: 2 kg/)
    expect(lines[1].length).toBeLessThan(200)
    expect(lines[0]).toMatch(
      /: 1 kg \(alternatives found: 1\.5 kg\) \[industry\/medium\] — maker\.example\/sheet-1\.pdf$/
    )
  })

  it('keeps the number of pieces when it shortens a label: a set mass is not one piece', () => {
    const latest = call('latest', 100, '2026-11-15T18:00:00Z')
    latest.findings[2] = {
      ...latest.findings[2],
      text: `latest part 3 (${'powder-coated hollow section, '.repeat(4)}) (12 pieces): 3 kg`
    }
    const line = masses(researchSection([latest]), 'latest')[2]
    expect(line).toMatch(/^- latest part 3 \(powder-coated[^\n]*… \(12 pieces\): 3 kg/)
  })

  it("lists every mass of the newest call when two products' large calls do not fit, the other product's counted", () => {
    // Labels near the length a short line keeps: two such calls overflow the section even as bare lines.
    const long = (label: string, asked: string) => {
      const c = call(label, 100, asked)
      c.question = `Bill of materials: ${label} product`
      for (const f of c.findings)
        if ('component' in f)
          f.text = f.text.replace('(galvanised steel)', '(galvanised structural steel S235, EN 10025-2)')
      return c
    }
    const section = researchSection([
      long('first', '2026-11-14T18:00:00Z'),
      long('second', '2026-11-15T18:00:00Z')
    ])
    expect(masses(section, 'second')).toHaveLength(100)
    expect(section).toContain('(+100 earlier part masses not listed: 100 industry)')
    expect(section).not.toContain('more lines not shown')
  })

  it("folds a long history of the same product's checks before the newest call's masses could be cut", () => {
    // Sixty earlier checks of the product, each a full summary line: their history alone outgrows the section.
    const history = Array.from({ length: 60 }, (_, i) => ({
      question: 'Bill of materials: trolley',
      asked: `2026-11-${String(1 + (i % 7)).padStart(2, '0')}T18:00:00Z`,
      context: `variant ${i}: ${'with the long handle and the wide basket, '.repeat(3)}`,
      bom_check: { summary: `Check ${i}: ${'every requested component came back with a mass; '.repeat(6)}` },
      findings: []
    }))
    const section = researchSection([...history, call('latest', 100, '2026-11-15T18:00:00Z')])
    expect(masses(section, 'latest')).toHaveLength(100)
    expect(section).toContain('60 earlier checks not shown (asked 2026-11-01 – 2026-11-04)')
  })

  it("keeps the newest call's masses when its own check is as long as the log allows", () => {
    // Twelve versions of twelve entries each, every name at the backend's 120 characters: longer than the section.
    const latest = {
      ...call('latest', 100, '2026-11-15T18:00:00Z'),
      bom_check: {
        summary: 'latest check',
        versions: {
          conflict: true,
          used: Array.from({ length: 12 }, (_, v) => ({
            version: `Version ${v}`,
            entries: Array.from({ length: 12 }, (_, k) =>
              `${'component name '.repeat(8)}${v}.${k}`.slice(0, 120)
            )
          }))
        }
      }
    }
    const section = researchSection([latest])
    expect(section).toContain('more lines not shown]')
    expect(masses(section, 'latest')).toHaveLength(100)
  })

  it('fits a hundred bare lines at their longest: long labels, figures of seventeen digits, no source', () => {
    const latest = {
      question: 'Bill of materials: trolley',
      asked: '2026-11-15T18:00:00Z',
      bom_check: {
        summary: 's'.repeat(600),
        versions: {
          conflict: true,
          used: Array.from({ length: 12 }, (_, v) => ({
            version: `Version ${v}`,
            entries: Array.from({ length: 12 }, (_, k) => `${'x'.repeat(115)}${v}.${k}`)
          }))
        }
      },
      findings: Array.from({ length: 100 }, (_, i) => {
        const mass = 0.1234567890123456 + i
        return {
          text: `latest part ${i + 1} ${'(stainless fine-grained structural steel) '.repeat(3)}(12 pieces): ${mass} kg`,
          sources: i % 2 ? ['https://maker.example/x'] : [],
          component: `latest part ${i + 1}`,
          mass_kg: mass,
          ...(i % 2 ? { unsourced_kg: 0.0123456789012345 } : { unsourced: true })
        }
      })
    }
    const section = researchSection([latest])
    expect(section.length).toBeLessThanOrEqual(14_900)
    const lines = masses(section, 'latest')
    expect(lines).toHaveLength(100)
    expect(lines[0]).toMatch(/\(12 pieces\): 0\.1234567890123456 kg — NO SOURCE$/)
    expect(lines[1]).toMatch(/: 1\.1234567890123457 kg — partly NO SOURCE$/)
  })

  it('cuts whole lines only after the newest call: its product comes first, its masses all listed', () => {
    // Eight earlier products with long checks: even with their masses counted, the section has to lose lines.
    const earlier = Array.from({ length: 8 }, (_, i) => ({
      ...call(`p${i}`, 10, '2026-11-14T18:00:00Z'),
      question: `Bill of materials: product ${i}`,
      bom_check: {
        summary: `Check of product ${i}: ${'every requested component came back with a mass; '.repeat(20)}`
      }
    }))
    const newest = {
      ...call('latest', 100, '2026-11-15T18:00:00Z'),
      question: 'Bill of materials: product new'
    }
    const section = researchSection([...earlier, newest])
    expect(section).toContain('more lines not shown]')
    expect(masses(section, 'latest')).toHaveLength(100)
    expect(section.indexOf('BILL OF MATERIALS: product new')).toBeLessThan(
      section.indexOf('BILL OF MATERIALS: product 0')
    )
  })
})

describe('the health check beside the research section', () => {
  const entry = {
    severity: 'info',
    code: 'bom_research_on_record',
    message: 'The bill-of-materials research has 2 part masses on record …\n- pegs: 0.2 kg\n- roof: 2.2 kg',
    parts: 2,
    remarks: [
      "'pegs' (0.2 kg): parameter 'm_pegs' has this value, and no formula leads from it to a positive input."
    ]
  }
  const other = { severity: 'warning', code: 'unit_mismatch', message: 'kept as it is' }
  const health = { ok: true, findings: [other, entry] }

  it('cuts the list of part masses to its count and its remarks where the section lists them', () => {
    const section = researchSection([t4Entry()])
    expect(section).toContain('Part masses found')
    const cut = healthBesideResearch(health, section) as { ok: boolean; findings: Record<string, unknown>[] }
    expect(cut.ok).toBe(true)
    expect(cut.findings[0]).toBe(other)
    expect(cut.findings[1]).toEqual({
      severity: 'info',
      code: 'bom_research_on_record',
      parts: 2,
      message:
        'The bill-of-materials research has 2 part masses on record, listed under RESEARCH ON RECORD ("Part masses ' +
        'found"). The health check compares none of them with the model. Its remarks say where a parameter leads, ' +
        "not that a part is missing: 'pegs' (0.2 kg): parameter 'm_pegs' has this value, and no formula leads " +
        'from it to a positive input.'
    })
    const quiet = healthBesideResearch({ findings: [{ ...entry, parts: 1, remarks: [] }] }, section) as {
      findings: { message: string }[]
    }
    expect(quiet.findings[0].message).toContain('has 1 part mass on record')
    expect(quiet.findings[0].message).toMatch(/It has no remark on any of them\.$/)
  })

  it('leaves the health check whole where the dossier has no part masses beside it', () => {
    expect(healthBesideResearch(health, '')).toBe(health)
    const web = researchSection([{ question: 'Zinc coating?', findings: [{ text: '0.14 kg', sources: [] }] }])
    expect(web).not.toBe('')
    expect(healthBesideResearch(health, web)).toBe(health)
    expect(healthBesideResearch(null, researchSection([t4Entry()]))).toBeNull()
    // A section that counts part masses it had no room for does not replace the health check's list.
    const cut =
      'RESEARCH ON RECORD …\nPart masses found (asked 2026-11-14):\n  (+7 earlier part masses not listed: 7 industry)'
    expect(healthBesideResearch(health, cut)).toBe(health)
    // Nor does one cut by whole lines, which may have taken the count with them.
    const lines = 'RESEARCH ON RECORD …\nPart masses found (asked 2026-11-14):\n[12 more lines not shown]'
    expect(healthBesideResearch(health, lines)).toBe(health)
    expect(healthBesideResearch({ error: 'x' }, researchSection([t4Entry()]))).toEqual({ error: 'x' })
  })
})
