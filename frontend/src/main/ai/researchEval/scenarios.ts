/**
 * The research eval's scenarios (research-eval.test.ts runs them): what each one asks the research legs and which
 * gates its result is held to. Each probes a different failure surface:
 *
 *   - `ref-wheelbarrow`, `ref-shelf`, `ref-soap` — three real products (researchEval/reference.ts) with what is
 *     public about them kept apart from what is not: a published tub weight against a frame nobody publishes,
 *     two versions of a shelf (5-mm boards and 14.1 kg against 4-mm boards and 13 kg), a soap whose printed
 *     ingredient list is public and whose shares are not. The calls are those a user's chat made.
 *   - `web-eol-steel`   — a question that IS answerable from official sources (Destatis/UBA/Eurostat). A run
 *                         that comes back without one has regressed on source steering, whatever else it found.
 *   - `web-lifespan`    — a question that is NOT (no test institute covers folding gazebos). What matters
 *                         here is honest tagging and the figure check of its weak figures.
 *   - `web-domains-set` — the caller names the hosts; every source must sit on them.
 *   - `bom-pet-bottle`, `bom-enumerate`, `bom-hard-part` — known mass ranges, the enumerating leg, and a part
 *                         that is hard to put a mass on.
 *
 * A scenario researches with the cap and the stop it is handed and judges what came back. The runner owns
 * everything around it: the spend ceilings, the provider's lookups, the citation judge and the report.
 */
import type { BomItem } from '../bomAnswer'
import { researchBom, type BomResult } from '../researchBom'
import { researchWeb, type WebFinding } from '../subagent'
import { REFERENCE_PRODUCTS, type ReferenceProduct } from './reference'
import {
  accuracy,
  balanceJudged,
  bomIntegrity,
  carryingByMass,
  carryingFindings,
  carryingFromParts,
  partValues,
  referenceGates,
  type GateKind,
  type GateResult,
  type PartScore
} from './score'

/** What a scenario's run gets: the cap under test and the run's own stop and meter. */
export interface Run {
  lookups: number
  signal: AbortSignal
  onCost: (model: string, u: { cost?: number }) => void
  onProgress: (note: string) => void
}

/** What a scenario hands back to be judged and recorded. */
export interface Scored {
  gates: GateResult[]
  /** Every finding, for the tally of source classes. */
  findings: WebFinding[]
  /** The findings the result rests on: what the citation judge reads. */
  carrying: WebFinding[]
  sources: string[]
  accuracy?: { score: number; parts: PartScore[] }
  note?: string
  detail?: unknown
}

export interface Scenario {
  name: string
  title: string
  run: (run: Run) => Promise<Scored>
}

/** One gate of one run, as the runner scores and records it. */
export const gate = (kind: GateKind, id: string, label: string, ok: boolean | null): GateResult => ({
  id,
  kind,
  label,
  ok
})
/** A BOM's entries as findings: for the source-class tally and, without a reference, for the judge. */
const asFindings = (items: BomItem[]): WebFinding[] =>
  items.map((i) => ({
    text: `${i.component} (${i.material}): ${i.mass_kg} kg`,
    sources: i.source_url ? [i.source_url] : [],
    ...(i.source_class ? { source_class: i.source_class } : {})
  }))

const bomDetail = (r: BomResult): Record<string, unknown> => ({
  summary: r.summary,
  items: r.items.map((i) => `${i.component}: ${i.mass_kg} kg (${i.confidence ?? '–'})`),
  unresolved: r.unresolved,
  sum_kg: r.sum_kg,
  balance_ok: r.balance_ok,
  totals_found: r.totals_found,
  total_used: r.total_used,
  versions: r.versions,
  follow_up: r.follow_up,
  coverage: r.coverage,
  evidence: r.evidence.length,
  cited_by_search: r.items.map((i) => i.cited_by_search)
})

function referenceScenario(p: ReferenceProduct, model: string): Scenario {
  return {
    name: p.name,
    title: p.title,
    run: async (run) => {
      const r = await researchBom({
        ...p.call,
        model,
        webLookups: run.lookups,
        signal: run.signal,
        onCost: run.onCost,
        onProgress: run.onProgress
      })
      const values = partValues(p.parts, r)
      return {
        gates: referenceGates(p.gates, r, values),
        findings: asFindings(r.items),
        carrying: carryingFromParts(values, r),
        sources: r.sources,
        accuracy: accuracy(values),
        note: r.note,
        detail: {
          ...bomDetail(r),
          ...(r.recipe
            ? {
                recipe: {
                  formulation: r.recipe.formulation,
                  closes: r.recipe.closes,
                  lines: r.recipe.lines.map((l) => `${l.inci ?? l.name}: ${l.share_pct ?? '–'} %`),
                  missing_ingredients: r.recipe.missing_ingredients
                }
              }
            : {})
        }
      }
    }
  }
}

const PET_BOTTLE = '0.5 l PET single-use still water bottle (standard PCO 1881 neck), Germany'

/** Every scenario, researching with `model`. */
export const scenarios = (model: string): Scenario[] => [
  ...REFERENCE_PRODUCTS.map((p) => referenceScenario(p, model)),
  {
    name: 'web-eol-steel',
    title: 'answers an officially answerable question with an official source',
    run: async (run) => {
      const r = await researchWeb({
        question:
          'How is bulky-waste steel (e.g. discarded garden furniture frames) treated at end of life in ' +
          'Germany? Shares for material recycling vs energy recovery vs landfill, most recent statistics.',
        context:
          'Screening LCA, end-of-life modelling in Germany; official figures (Destatis, UBA, Eurostat) ' +
          'with their reference year preferred.',
        model,
        webLookups: run.lookups,
        signal: run.signal,
        onCost: run.onCost,
        onProgress: run.onProgress
      })
      const all = r.findings.map((f) => f.text).join('\n')
      // The question IS answerable from official sources (Destatis, UBA, EEA). Coming back without a single
      // official/industry finding or known official domain is the regression this scenario exists to catch.
      const strong =
        r.findings.some((f) => f.source_class === 'official' || f.source_class === 'industry') ||
        r.sources.some((u) => /destatis|umweltbundesamt|eurostat|europa\.eu|bmuv/.test(u))
      return {
        gates: [
          gate('fact', 'findings', 'came back with findings', r.findings.length > 0),
          gate('fact', 'recycling-share', 'names a recycling figure', /recycl/i.test(all) && /\d/.test(all)),
          gate(
            'fact',
            'official-source',
            'an official or industry source for an officially answerable question',
            strong
          )
        ],
        findings: r.findings,
        carrying: carryingFindings(r.findings),
        sources: r.sources,
        note: r.note,
        detail: { evidence: r.evidence.length, cited_by_search: r.findings.map((f) => f.cited_by_search) }
      }
    }
  },
  {
    name: 'web-lifespan',
    title: 'tags honestly on a question with no official answer',
    run: async (run) => {
      const r = await researchWeb({
        question:
          'What is the typical service life in years of a budget 3x3 m pop-up folding gazebo ' +
          '(powder-coated steel frame, polyester roof) used occasionally as private sun protection?',
        context:
          'Cradle-to-grave screening LCA of a 79 € budget folding gazebo sold in Germany; the service ' +
          'life drives the annualised result.',
        model,
        webLookups: run.lookups,
        signal: run.signal,
        onCost: run.onCost,
        onProgress: run.onProgress
      })
      const all = r.findings.map((f) => f.text).join('\n')
      return {
        // The class VALUES are the finding, not a gate: no test institute covers these, so media/community
        // plus a figure check that finds no stronger source is the honest outcome. That the tag is used at all
        // is the gate.
        gates: [
          gate('fact', 'findings', 'came back with findings', r.findings.length > 0),
          gate(
            'fact',
            'service-life',
            'names a service life in years or seasons',
            /\d/.test(all) && /year|jahr|season|saison/i.test(all)
          ),
          gate(
            'uncertainty',
            'classes-used',
            'findings carry a source class',
            r.findings.some((f) => f.source_class)
          )
        ],
        findings: r.findings,
        carrying: carryingFindings(r.findings),
        sources: r.sources,
        note: r.note,
        detail: {
          suggested_domains: r.suggested_domains,
          evidence: r.evidence.length,
          cited_by_search: r.findings.map((f) => f.cited_by_search),
          web_check: r.web_check
        }
      }
    }
  },
  // The caller names the hosts. Every source must then sit on them, and the engine's citations must arrive,
  // because this scenario runs on an engine that annotates (OpenRouter → Exa for the research default).
  {
    name: 'web-domains-set',
    title: 'keeps a caller-set domain list and comes back with engine citations',
    run: async (run) => {
      const r = await researchWeb({
        question:
          'How much municipal bulky waste (Sperrmüll) was collected in Germany in the most recent year ' +
          'with published statistics, in tonnes and kg per inhabitant?',
        context: 'Screening LCA; official statistics with their reference year.',
        domains: ['destatis.de', 'umweltbundesamt.de'],
        model,
        webLookups: run.lookups,
        signal: run.signal,
        onCost: run.onCost,
        onProgress: run.onProgress
      })
      // The allow list is mechanical: a source off the list means the provider ignored it.
      const offList = r.sources.filter((u) => !/destatis\.de|umweltbundesamt\.de/.test(u))
      return {
        gates: [
          gate(
            'integrity',
            'allow-list',
            'the hosts named are the hosts searched, and every source sits on them',
            JSON.stringify(r.domains) === JSON.stringify(['destatis.de', 'umweltbundesamt.de']) &&
              !offList.length
          ),
          gate('fact', 'findings', 'came back with findings', r.findings.length > 0),
          gate(
            'consistency',
            'engine-citations',
            'the engine’s url_citation annotations arrived',
            r.evidence.length > 0
          )
        ],
        findings: r.findings,
        carrying: carryingFindings(r.findings),
        sources: r.sources,
        note: r.note,
        detail: {
          domains: r.domains,
          off_list: offList,
          evidence: r.evidence.length,
          excerpts: r.evidence.filter((e) => e.excerpt).length
        }
      }
    }
  },
  {
    name: 'bom-pet-bottle',
    title: 'finds the known masses of a PET bottle and keeps the balance',
    run: async (run) => {
      const r = await researchBom({
        product: PET_BOTTLE,
        context:
          'Retail bottled water sold in Germany (one-way deposit system); research the bottle body, ' +
          'the closure and the label.',
        totalMassKg: 0.022,
        components: ['bottle body', 'cap (PCO 1881 closure)', 'label'],
        model,
        webLookups: run.lookups,
        signal: run.signal,
        onCost: run.onCost,
        onProgress: run.onProgress
      })
      // The ranges are wide on purpose — they catch an order-of-magnitude or unit slip, not a lightweighting
      // debate. Preforms for 0.5 l run ~12–28 g, PCO 1881 caps ~1–3 g.
      const body = r.items.find((i) => /body|bottle/i.test(i.component))
      const cap = r.items.find((i) => /cap|closure/i.test(i.component))
      return {
        gates: [
          ...bomIntegrity(r),
          gate('fact', 'masses', 'at least two parts with a mass', r.coverage.with_mass >= 2),
          gate(
            'fact',
            'all-sourced',
            'every figure names its page',
            r.items.every((i) => i.source_url && !i.unsourced)
          ),
          gate(
            'fact',
            'body',
            'a bottle body of 10–35 g',
            !!body && body.mass_kg >= 0.01 && body.mass_kg <= 0.035
          ),
          gate('fact', 'cap', 'a cap of 0.8–5 g', cap ? cap.mass_kg >= 0.0008 && cap.mass_kg <= 0.005 : null),
          gate('consistency', 'sum', 'the parts add up to 12–45 g', r.sum_kg >= 0.012 && r.sum_kg <= 0.045),
          balanceJudged(r)
        ],
        findings: asFindings(r.items),
        carrying: carryingByMass(r.items),
        sources: r.sources,
        note: r.note,
        detail: bomDetail(r)
      }
    }
  },
  // The enumerating leg must name the small parts and leave an unknown mass as null; the follow-up pass then
  // gets one short try per gap.
  {
    name: 'bom-enumerate',
    title: 'enumerates a product with its small parts, names what has no mass and follows up once',
    run: async (run) => {
      const r = await researchBom({
        product: PET_BOTTLE,
        context: 'Retail bottled water sold in Germany (one-way deposit system).',
        totalMassKg: 0.022,
        model,
        webLookups: run.lookups,
        signal: run.signal,
        onCost: run.onCost,
        onProgress: run.onProgress
      })
      return {
        gates: [
          ...bomIntegrity(r),
          gate('fact', 'parts', 'came back with parts', r.items.length > 0),
          gate('fact', 'small-parts', 'names more than one part', r.items.length + r.unresolved.length > 1),
          balanceJudged(r)
        ],
        findings: asFindings(r.items),
        carrying: carryingByMass(r.items),
        sources: r.sources,
        note: r.note,
        detail: bomDetail(r)
      }
    }
  },
  // A part whose mass is genuinely hard to source: either the follow-up finds it (and says so) or it stays
  // named under `unresolved` — never silently gone, never 0.
  {
    name: 'bom-hard-part',
    title: 'names a component it cannot put a mass on instead of dropping or guessing it',
    run: async (run) => {
      const r = await researchBom({
        product: PET_BOTTLE,
        context: 'Retail bottled water sold in Germany (one-way deposit system).',
        totalMassKg: 0.022,
        components: ['bottle body', 'label adhesive (hot-melt)'],
        model,
        webLookups: run.lookups,
        signal: run.signal,
        onCost: run.onCost,
        onProgress: run.onProgress
      })
      const adhesive = /adhesive|glue|hot-?melt/i
      return {
        gates: [
          ...bomIntegrity(r),
          // One of the two by construction: found with a source, or named as open — a leg that died is named
          // too, under its request.
          gate(
            'integrity',
            'named-not-dropped',
            'the adhesive is an entry or named as open',
            r.items.some((i) => adhesive.test(i.component)) ||
              r.unresolved.some((u) => adhesive.test(u.component))
          ),
          gate(
            'fact',
            'body',
            'a bottle-body entry came back',
            r.items.some((i) => /body|bottle/i.test(i.component))
          ),
          balanceJudged(r)
        ],
        findings: asFindings(r.items),
        carrying: carryingByMass(r.items),
        sources: r.sources,
        note: r.note,
        detail: bomDetail(r)
      }
    }
  }
]
