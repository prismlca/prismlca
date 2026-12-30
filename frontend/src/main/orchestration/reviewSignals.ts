/**
 * What a model's review priority is scored from, measured on the model as it passes its gates: the health
 * counts, the review findings left open, its results with the reference they are for, and every assumption
 * that still stands in the model with its input's share of the lead result. The backend keeps them with the
 * published model and scores them when the review is read (orchestration/review.py, scoring.py); here they
 * are only measured.
 *
 * The share of an input comes from one contribution analysis of the lead method: exact for an input from
 * outside the model (`meta.inputs`, by exchange uid); summed over the tree's nodes for an exchange or process
 * inside it (a process reached twice is two nodes). An exchange the tree does not show — an emission of its
 * process, or an input below the tree's cutoff — stays unknown: what the tree counts as the process's own is
 * a net figure, where an uptake and an emission of the same process cancel, so it bounds no single exchange.
 * A parameter of the model gets its share from one
 * sensitivity run over the assumed parameters: the lead result's relative change per relative change of the
 * parameter, the larger side — for a parameter that scales one input, that input's share. Anything neither
 * can place stays unknown, and the backend counts it in full. An assumption with a plausible range is measured on
 * that range as well (assumedRange.ts).
 */
import {
  contribution as analyse,
  parameters,
  tornado,
  type MethodScore,
  type ReviewEvidence,
  type Transport
} from './coreCalls'
import { movesOf } from './assumedRange'
import { modelMarkers } from './assumptions'
import { isStanding, type Assumption } from './runRecords'

/** The tree is cut where a node carries less than this share of the result. */
const CUTOFF = 0.005
/** How far the sensitivity run moves each parameter, either way. */
const STEP = 0.1

export interface Measured {
  health?: { errors: number; warnings: number }
  review?: ReviewEvidence | null
  results?: MethodScore[]
  reference?: { code: string; name?: string; unit?: string }
}

export interface ReviewSignals {
  health: { errors: number; warnings: number }
  review: { findings: number; open: Array<{ id: string; finding: string; grade: string | null }> }
  reference: { code: string; amount: number; unit: string; name: string }
  results: Array<{ method: string[]; score: number | null; unit: string }>
  lead: string[] | null
  /** `move`: how far the plausible range moves the lead result, where it could be calculated. */
  assumptions: Array<{ id: string; share: number | null; share_basis: string; move?: number }>
  deviations: string[]
}

interface TreeNode {
  db: string
  c: string
  imp: number
  shr: number
  x?: string
  ch?: TreeNode[]
}

interface Contribution {
  meta: { total: number; inputs?: Record<string, number> }
  tree: TreeNode
}

interface Tornado {
  baseline: number[]
  entries: Array<{
    param: string
    base: number
    low_value: number
    high_value: number
    low: number[]
    high: number[]
  }>
}

/** Each parameter's share of the lead result as the sensitivity run tells it: the relative change of the
 *  result per relative change of the parameter, the larger of the two sides, at most 1. A side the
 *  parameter's rule left no room counts for nothing; a parameter with neither is left out. */
export function elasticities(run: Tornado | null): Map<string, number> {
  const out = new Map<string, number>()
  const base = run?.baseline[0]
  if (!run || base === undefined || !Number.isFinite(base) || Math.abs(base) < 1e-12) return out
  for (const e of run.entries) {
    let best: number | null = null
    for (const [value, score] of [
      [e.low_value, e.low[0]],
      [e.high_value, e.high[0]]
    ]) {
      const moved = (value - e.base) / e.base
      if (!Number.isFinite(moved) || moved === 0 || !Number.isFinite(score)) continue
      best = Math.max(best ?? 0, Math.abs((score - base) / base / moved))
    }
    if (best !== null) out.set(e.param, Math.min(1, best))
  }
  return out
}

function walk(node: TreeNode, visit: (n: TreeNode) => void): void {
  visit(node)
  for (const c of node.ch ?? []) walk(c, visit)
}

/** Each standing assumption's share of the lead result, as far as one contribution analysis and one
 *  sensitivity run (`elastic`, by parameter name) tell it. */
export function sharesOf(
  contribution: Contribution | null,
  database: string,
  standing: Assumption[],
  elastic: Map<string, number> = new Map()
): ReviewSignals['assumptions'] {
  const total = contribution?.meta.total ?? 0
  const known = !!contribution && Number.isFinite(total) && Math.abs(total) >= 1e-12
  const byUid = new Map<string, number>()
  const byProcess = new Map<string, number>()
  if (known) {
    walk(contribution.tree, (n) => {
      if (n.x) byUid.set(n.x, (byUid.get(n.x) ?? 0) + Math.abs(n.imp))
      if (n.db === database) byProcess.set(n.c, (byProcess.get(n.c) ?? 0) + Math.abs(n.shr))
    })
  }
  return standing.map((a) => {
    const t = a.target
    if (t.kind === 'parameter') {
      const share = t.database === database ? elastic.get(t.name) : undefined
      return share === undefined
        ? { id: a.id, share: null, share_basis: 'not in the sensitivity run' }
        : { id: a.id, share, share_basis: 'sensitivity' }
    }
    if (!known) return { id: a.id, share: null, share_basis: 'no contribution analysis' }
    if (t.kind === 'exchange') {
      const outside = contribution.meta.inputs?.[t.exchange]
      if (typeof outside === 'number')
        return { id: a.id, share: Math.abs(outside / total), share_basis: 'exact' }
      const inside = byUid.get(t.exchange)
      if (inside !== undefined)
        return { id: a.id, share: Math.min(1, inside / Math.abs(total)), share_basis: 'tree' }
      return { id: a.id, share: null, share_basis: 'not in the analysis' }
    }
    if (t.kind === 'process') {
      const s = byProcess.get(t.code)
      return s === undefined
        ? { id: a.id, share: null, share_basis: 'not in the analysis' }
        : { id: a.id, share: Math.min(1, s), share_basis: 'tree' }
    }
    return { id: a.id, share: null, share_basis: 'not in the analysis' }
  })
}

/** The assumptions that still stand in the model: not replaced or dropped, and their block (own marker, or
 *  the original's for one the copy came with) is in it. */
export async function standingAssumptions(
  api: Transport,
  database: string,
  all: Assumption[]
): Promise<Assumption[]> {
  if (!all.length) return []
  const found = await modelMarkers(api, database)
  return all.filter((a) => isStanding(a) && found.has(a.marker ?? a.id))
}

export async function collectSignals(
  api: Transport,
  database: string,
  measured: Measured,
  lead: string[] | null,
  all: Assumption[]
): Promise<ReviewSignals> {
  const ref = measured.reference
  const standing = await standingAssumptions(api, database, all)
  let contribution: Contribution | null = null
  let elastic = new Map<string, number>()
  let moves = new Map<string, number>()
  if (lead && ref?.code) {
    // A share that cannot be measured stays unknown and counts in full.
    if (standing.some((a) => a.target.kind !== 'parameter'))
      contribution = await analyse<Contribution>(api, database, ref.code, lead, CUTOFF).catch(() => null)
    const assumed = new Set(
      standing.flatMap((a) =>
        a.target.kind === 'parameter' && a.target.database === database ? [a.target.name] : []
      )
    )
    if (assumed.size) {
      // Only names the model has: the run refuses a name it does not know, and would leave every other out.
      const own = await parameters(api, database).catch(() => [])
      const names = own.map((p) => p.name).filter((n) => assumed.has(n))
      if (names.length)
        elastic = elasticities(
          await tornado<Tornado>(api, database, ref.code, lead, names, STEP).catch(() => null)
        )
      const held = new Map(
        own.flatMap((p) =>
          typeof p.amount === 'number' ? [[p.name, { value: p.amount, unit: p.unit }] as const] : []
        )
      )
      moves = await movesOf(api, database, ref.code, lead, standing, held)
    }
  }
  const findings = measured.review?.findings ?? []
  return {
    health: measured.health ?? { errors: 0, warnings: 0 },
    review: {
      findings: findings.length,
      open: findings
        .filter((f) => f.resolution === 'open')
        .map((f) => ({ id: f.id, finding: f.finding, grade: f.grade ?? null }))
    },
    reference: { code: ref?.code ?? '', amount: 1, unit: ref?.unit ?? '', name: ref?.name ?? '' },
    results: (measured.results ?? []).map((r) => ({ method: r.method, score: r.score, unit: r.unit ?? '' })),
    lead,
    assumptions: sharesOf(contribution, database, standing, elastic).map((a) => {
      const move = moves.get(a.id)
      return move === undefined ? a : { ...a, move }
    }),
    // The profile gate refuses what deviates; a flagged, justified deviation has no record yet.
    deviations: []
  }
}
