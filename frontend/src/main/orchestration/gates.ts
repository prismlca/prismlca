/**
 * The gates a worker's model passes before it is published for review: deterministic checks of the
 * model as it is, never of what the worker said about it. They only read, so they may run again after an
 * interruption. All of them run, so the report says everything at once; the first failure is what the
 * next attempt is told first.
 *
 * finished · reference · computed · health · profile · assumptions_in_model · review
 *
 * A work order's plan carried out without an AI worker passes only the gates that tell whether a change broke
 * the model (`maintenanceGates`): the rest check a worker's build, which a plan's few steps never were. A model
 * given back to review without a run (`recomputeGates`) passes every gate a model can pass without a worker.
 */
import { checkAssumptions } from './assumptions'
import {
  computeMethods,
  databases,
  graph,
  health,
  modelState,
  referenceCandidates,
  reviewEvidence,
  study,
  type Tag,
  type Transport
} from './coreCalls'
import type { Measured } from './reviewSignals'
import type { Assumption, GateReport, Profile } from './runRecords'

export interface GateInput {
  api: Transport
  database: string
  profile: Profile
  finishStatus: string | null
  assumptions: Assumption[]
  /** Filled with what the gates read on the way, for the review priority (reviewSignals.ts). */
  measured?: Measured
  /** A model changed for a work order: the profile gate stays out, because the order asks for one change
   *  and the model may predate the profile as it is now. */
  workOrder?: boolean
}

type Line = GateReport['gates'][number]

const fold = (s: string): string =>
  s
    .normalize('NFKD')
    .replace(/[̀-ͯ]/g, '')
    .toLowerCase()
    .replace(/[^a-z0-9]/g, '')

/** The tag dimension of life-cycle stages, by the names the backend folds into one (engine/tag_groups.py). */
const STAGE_NAMES = new Set([
  'lifecyclephase',
  'lifecyclephases',
  'lifecyclestage',
  'lifecyclestages',
  'lifephase',
  'phase',
  'phases',
  'stage',
  'stages'
])

const methodName = (m: unknown): string => (Array.isArray(m) ? m.join(' › ') : String(m))

async function reference(
  api: Transport,
  db: string,
  measured: Measured
): Promise<{ line: Line; code: string | null }> {
  const roots = (await referenceCandidates(api, db)).filter((c) => c.is_root)
  if (roots.length === 1) {
    measured.reference = { code: roots[0].code, name: roots[0].name, unit: roots[0].unit }
    return {
      line: { gate: 'reference', ok: true, detail: `“${roots[0].name}” (${roots[0].code})` },
      code: roots[0].code
    }
  }
  const detail = roots.length
    ? `${roots.length} processes are used by no other: ${roots.map((r) => `“${r.name}” (${r.code})`).join(', ')}. ` +
      'A model ends in one reference process: link the others into it, or remove them.'
    : 'Every process is used by another (a cycle), so the model has no reference process.'
  return { line: { gate: 'reference', ok: false, detail }, code: null }
}

async function computed(
  api: Transport,
  db: string,
  code: string | null,
  methods: string[][],
  measured: Measured
): Promise<Line> {
  if (!methods.length) return { gate: 'computed', ok: true, detail: 'The profile names no methods.' }
  if (!code)
    return {
      gate: 'computed',
      ok: false,
      detail: 'Not calculated: the model has no single reference process.'
    }
  const out = await computeMethods(api, db, code, methods)
  measured.results = out.results
  const missing = (out.not_computed ?? []).map((n) => methodName(n.method))
  const empty = out.results.filter((r) => typeof r.score !== 'number' || !Number.isFinite(r.score))
  if (missing.length || empty.length)
    return {
      gate: 'computed',
      ok: false,
      detail: [
        missing.length ? `Not calculated: ${missing.join('; ')}.` : '',
        empty.length ? `No finite result: ${empty.map((r) => methodName(r.method)).join('; ')}.` : ''
      ]
        .filter(Boolean)
        .join(' ')
    }
  return { gate: 'computed', ok: true, detail: `${out.results.length} method(s) give a result.` }
}

async function healthy(api: Transport, db: string, allowed: number, measured: Measured): Promise<Line> {
  const h = await health(api, db)
  const errors = h.summary?.error ?? 0
  measured.health = { errors, warnings: h.summary?.warning ?? 0 }
  if (errors <= allowed)
    return { gate: 'health', ok: true, detail: `${errors} error(s), ${h.summary?.warning ?? 0} warning(s).` }
  const first = (h.findings ?? [])
    .filter((f) => f.severity === 'error')
    .slice(0, 5)
    .map((f) => f.message)
    .filter(Boolean)
  return {
    gate: 'health',
    ok: false,
    detail: `check_model_health finds ${errors} error(s)${first.length ? `: ${first.join(' | ')}` : ''}.`
  }
}

async function matchesProfile(api: Transport, db: string, profile: Profile): Promise<Line> {
  const problems: string[] = []
  const s = await study(api, db)
  if (!String(s.functional_unit ?? '').trim()) problems.push('The study names no functional unit.')
  if (profile.boundary && !fold(String(s.system_boundaries ?? '')).includes(fold(profile.boundary)))
    problems.push(`The study's system boundary does not say ${profile.boundary}, as the profile does.`)
  const g = await graph(api, db)
  const background = profile.background?.database
  if (background) {
    const kinds = new Map((await databases(api)).map((d) => [d.name, d.kind]))
    const used = new Set((g.bg_nodes ?? []).map((n) => n.database).filter((d): d is string => !!d))
    const others = [...used].filter((d) => kinds.get(d) === 'background' && d !== background)
    if (others.length)
      problems.push(`Inputs come from ${others.join(', ')}; the profile's background is ${background} alone.`)
  }
  const stages = new Set((profile.stages ?? []).map((v) => fold(v)))
  if (stages.size) {
    const tags: Tag[] = [
      ...g.nodes.flatMap((n) => n.tags ?? []),
      ...g.edges.flatMap((e) => e.tags ?? []),
      ...(g.bg_edges ?? []).flatMap((e) => e.tags ?? [])
    ]
    const stray = [
      ...new Set(
        tags
          .filter((t) => STAGE_NAMES.has(fold(t.dimension)) && !stages.has(fold(t.value)))
          .map((t) => t.value)
      )
    ]
    if (stray.length)
      problems.push(
        `Stage tags outside the profile's stages: ${stray.join(', ')} (use only ${(profile.stages ?? []).join(', ')}).`
      )
  }
  return problems.length
    ? { gate: 'profile', ok: false, detail: problems.join(' ') }
    : { gate: 'profile', ok: true, detail: 'Study, background and stage tags as in the profile.' }
}

async function reviewed(api: Transport, db: string, measured: Measured): Promise<Line> {
  const ev = await reviewEvidence(api, db)
  measured.review = ev
  if (!ev) return { gate: 'review', ok: false, detail: 'review_model has not run on this model.' }
  const now = await modelState(api, db)
  if (ev.fp_schema !== null && ev.fp_schema !== now.schema)
    return {
      gate: 'review',
      ok: false,
      detail:
        'The last review_model was recorded by an earlier version of PrismLCA: run it again on the final state.'
    }
  if (ev.model_fingerprint !== now.model)
    return {
      gate: 'review',
      ok: false,
      detail:
        'The model was edited after the last review; a review_model call with "resolutions" only records ' +
        'outcomes, it is not a review. Run review_model again without "resolutions" (the reference process as ' +
        "code, a method of the profile) after your last edit, then record each finding's outcome. If that " +
        'review asks for a change you make, review once more: the last review has to see the final model. A ' +
        'finding you reject or leave open is answered by its "reason", not by a new comment or limitation.'
    }
  if (!ev.complete || ev.partial)
    return {
      gate: 'review',
      ok: false,
      detail:
        'The last review saw an incomplete dossier' +
        (ev.gaps.length ? ` (${ev.gaps.join('; ')})` : '') +
        ': run review_model again with the reference process as code and a method of the profile.'
    }
  if (!ev.tagged && !ev.no_findings)
    return {
      gate: 'review',
      ok: false,
      detail:
        "The reviewer's answer carried no finding ids, so nobody can tell what it found: run review_model again."
    }
  if (ev.unresolved.length)
    return {
      gate: 'review',
      ok: false,
      detail:
        `Findings ${ev.unresolved.join(', ')} have no outcome on record: call review_model with "resolutions" ` +
        '(fixed, rejected with the reason, or open with the reason).'
    }
  return {
    gate: 'review',
    ok: true,
    detail: ev.no_findings
      ? 'Reviewed, no findings.'
      : `Reviewed; ${ev.findings.length} finding(s), each with an outcome.`
  }
}

/** The report of these gates: passed when every one holds, the first that does not named first. */
function verdict(gates: Line[]): GateReport {
  const failed = gates.find((g) => !g.ok)
  return { passed: !failed, first: failed ? `${failed.gate}: ${failed.detail}` : null, gates }
}

/** Run every gate on the model and say what holds. */
export async function runGates(input: GateInput): Promise<GateReport> {
  const { api, database: db, profile } = input
  const methods = profile.methods ?? []
  const gates: Line[] = [
    input.finishStatus === 'done'
      ? { gate: 'finished', ok: true, detail: 'The attempt finished with "done".' }
      : { gate: 'finished', ok: false, detail: 'The attempt did not finish with "done".' }
  ]
  const measured = input.measured ?? {}
  const ref = await reference(api, db, measured)
  gates.push(ref.line)
  gates.push(await computed(api, db, ref.code, methods, measured))
  gates.push(await healthy(api, db, profile.done?.health_errors ?? 0, measured))
  if (!input.workOrder) gates.push(await matchesProfile(api, db, profile))
  const a = await checkAssumptions(api, db, input.assumptions)
  gates.push({ gate: 'assumptions_in_model', ok: a.ok, detail: a.detail })
  // Every model passes review_model, whatever the profile says about a person reviewing it afterwards:
  // that setting decides what happens after publishing, not whether the run checks its own work.
  gates.push(await reviewed(api, db, measured))
  return verdict(gates)
}

/**
 * The gates after a plan was carried out on a model: one reference process, every method calculates, and no
 * more health errors than the profile allows or the model had before the plan (a plan is not asked to repair
 * what it did not touch).
 */
export async function maintenanceGates(input: {
  api: Transport
  database: string
  profile: Profile
  healthBefore: number
  measured: Measured
}): Promise<GateReport> {
  const { api, database: db, profile, measured } = input
  const ref = await reference(api, db, measured)
  const allowed = Math.max(profile.done?.health_errors ?? 0, input.healthBefore)
  const gates: Line[] = [
    ref.line,
    await computed(api, db, ref.code, profile.methods ?? [], measured),
    await healthy(api, db, allowed, measured)
  ]
  return verdict(gates)
}

/**
 * The gates of an outdated model given back to review without a run (backend returning.py): one reference process,
 * every indicator of the current profile calculates, no more health errors than the profile allows, and study,
 * background and stage tags as in the profile. What only a worker can pass — its attempt finished, the assumptions
 * it recorded in the model, its last review_model — stays as the run that built the model left it.
 */
export async function recomputeGates(input: {
  api: Transport
  database: string
  profile: Profile
  measured: Measured
}): Promise<GateReport> {
  const { api, database: db, profile, measured } = input
  const ref = await reference(api, db, measured)
  return verdict([
    ref.line,
    await computed(api, db, ref.code, profile.methods ?? [], measured),
    await healthy(api, db, profile.done?.health_errors ?? 0, measured),
    await matchesProfile(api, db, profile)
  ])
}
