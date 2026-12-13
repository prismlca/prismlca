import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs'
import { join } from 'node:path'
import { afterAll, describe, expect, it, vi } from 'vitest'
import { DEFAULT_RESEARCH_WEB_LOOKUPS, clampResearchWebLookups } from '../../shared/aiDefaults'
import { probeUrl, supportCheck, type SupportCheck, type UrlProbe } from './researchEval/citations'
import { readRecords } from './researchEval/generations'
import { gate, scenarios, type Scenario, type Scored } from './researchEval/scenarios'
import {
  capGate,
  citationGate,
  feeText,
  SKIPPED_FOR_BUDGET,
  summarise,
  type PartScore,
  type RunRecord,
  type WebRequest,
  lookupsText
} from './researchEval/score'
import { RESEARCH_MODEL, legEffort, retryCanHelp } from './subagent'
import { effortFor } from './researchEval/effort'

/**
 * LIVE evals for the research sub-agents — the instrument to run BEFORE switching the research model or the
 * lookup cap, not a CI resident. **Opt-in** — skipped unless PRISM_EVAL_LIVE=1, so `npm test` stays offline,
 * fast and free:
 *
 *     PRISM_EVAL_LIVE=1 npm run eval:research                                    # every scenario, the app's cap
 *     PRISM_EVAL_LIVE=1 PRISM_EVAL_ONLY=ref npm run eval:research                # the three reference products
 *     PRISM_EVAL_LIVE=1 PRISM_EVAL_ONLY=ref PRISM_EVAL_LOOKUPS=4,8 PRISM_EVAL_REPEAT=3 npm run eval:research
 *     PRISM_EVAL_LIVE=1 PRISM_EVAL_MODEL=z-ai/glm-5.3-flash npm run eval:research
 *
 * Switches:
 *   PRISM_EVAL_LOOKUPS      the lookup caps to compare (Settings → AI → Limits), comma-separated, clamped as the
 *                           app clamps them; default the app's default. Every scenario runs once per cap, and the
 *                           cap is saved with the run — the legs get it exactly as the app passes it (agent.ts).
 *   PRISM_EVAL_REPEAT       runs per scenario and cap (default 1). One run says what CAN happen; three are a
 *                           pilot that shows the spread, not proof of a regression.
 *   PRISM_EVAL_BUDGET_USD   the whole run's spend ceiling (default 6): no scenario starts once it is spent.
 *   PRISM_EVAL_RUN_USD      one run's ceiling (default 1): its research is stopped there, and the run is
 *                           reported as stopped, not scored.
 *   PRISM_EVAL_ONLY         scenario names (or parts of them), comma-separated.
 *   PRISM_EVAL_MODEL, PRISM_EVAL_JUDGE_MODEL   the research model and the citation judge.
 *   PRISM_EVAL_EFFORT       the legs' reasoning effort, as `researchEffort` in the model's catalogue row would set
 *                           it (researchEval/effort.ts); default each row's own.
 * The key comes from OPENROUTER_API_KEY, else the checkout's .secrets/openrouter-key. The keys stored in the app
 * cannot serve here: the app decrypts them only for itself.
 *
 * No backend and no Electron: the legs never touch the model, so this drives researchWeb / researchBom
 * directly, through the scenarios in researchEval/scenarios.ts — each probes a different failure surface.
 *
 * How a run is scored (researchEval/score.ts): by gates — each met, missed, or not applicable to what came back
 * — and the result is each gate's hit rate per scenario and cap. Integrity gates fail the run: the code's own
 * promises (a figure names its page or says it has none, an open list stays unjudged, the hosts named are the
 * hosts searched, a requested part is never silently gone), the floor that not every source is dead, and the
 * lookup cap: no request may run more lookups of one tool than the cap, by OpenRouter's generation record. Every
 * other gate is counted, not asserted: a live page moves, a model varies, and one miss among three runs is the
 * spread, not a verdict. The reference products add an accuracy weighted by the share of the climate result
 * each part carries. The citation judge reads the findings a result rests on — the parts that carry the most,
 * the findings with a figure — and its verdicts are a gate as well. Per run, too: cost, time, the lookups per
 * request and tool (the cap holds for each tool on its own), and the search fee with its share of the cost; a cap
 * that no request reaches cannot make a difference. OpenRouter's usage report counts the searches asked for, the
 * ones refused at the cap included, and no pages; so after each run, beside the judging, the eval reads every
 * request's generation record (free of charge, researchEval/generations.ts), which says what ran and what it
 * cost. A run whose research the provider refused (the key, the account's limit, the model's routing) is reported,
 * not scored, and fails; the runs after it do not start. So is a run in which no request got a reply, without ending
 * the series. Requests that failed beside others that answered are listed with their run, which is scored as the app
 * would have answered.
 *
 * A run takes minutes per scenario and costs cents to a few dimes in model and web-search fees. Everything lands
 * in frontend/.eval-out/research-last-run.json — every run, and the summary per scenario and cap.
 */

const LIVE = process.env.PRISM_EVAL_LIVE === '1'
const MODEL = process.env.PRISM_EVAL_MODEL || RESEARCH_MODEL
const EFFORT = effortFor(MODEL, process.env.PRISM_EVAL_EFFORT, legEffort)
/** The judge only reads and compares — cheap, but it must read well. Override to taste. */
const JUDGE = process.env.PRISM_EVAL_JUDGE_MODEL || 'google/gemini-4-hydrogen'
const ONLY = (process.env.PRISM_EVAL_ONLY?.toLowerCase() ?? '')
  .split(',')
  .map((s) => s.trim())
  .filter(Boolean)
const REPO = join(__dirname, '..', '..', '..', '..')
const REPORT_DIR = join(REPO, 'frontend', '.eval-out')

/** The caps as Settings would store them, each once; the app's default when none is given. */
function lookupCaps(raw: string | undefined): number[] {
  const caps = (raw ?? '')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean)
    .map((s) => {
      if (!Number.isFinite(Number(s))) throw new Error(`PRISM_EVAL_LOOKUPS: "${s}" is not a number`)
      return clampResearchWebLookups(Number(s))
    })
  return caps.length ? [...new Set(caps)] : [DEFAULT_RESEARCH_WEB_LOOKUPS]
}

const positive = (raw: string | undefined, fallback: number): number => {
  const n = Number(raw)
  return Number.isFinite(n) && n > 0 ? n : fallback
}

const LOOKUPS = lookupCaps(process.env.PRISM_EVAL_LOOKUPS)
const REPEAT = Math.min(10, Math.round(positive(process.env.PRISM_EVAL_REPEAT, 1)))
const BUDGET_USD = positive(process.env.PRISM_EVAL_BUDGET_USD, 6)
const RUN_USD = positive(process.env.PRISM_EVAL_RUN_USD, 1)

/**
 * The provider's lookups per request, read off the usage report of every web-searching request while a run is
 * on, every request of the run's research that failed, and how many came to the end of their reply. Wrapped
 * around the real client, so the requests themselves are untouched. A usage report alone proves no reply: the
 * engine books a stream that failed after it began with an empty one, before the error.
 */
const tap = vi.hoisted(() => ({
  requests: null as WebRequest[] | null,
  failures: null as unknown[] | null,
  answered: null as { n: number } | null
}))
vi.mock('./models', async (importOriginal) => {
  const { evalEffort: effort, withResearchEffort } = await import('./researchEval/effort')
  return withResearchEffort(
    await importOriginal<typeof import('./models')>(),
    effort(process.env.PRISM_EVAL_EFFORT)
  )
})
vi.mock('./client', async (importOriginal) => {
  const real = await importOriginal<typeof import('./client')>()
  const { lookupsIn } = await import('./researchEval/score')
  return {
    ...real,
    streamChat: async function* (opts: Parameters<typeof real.streamChat>[0]) {
      try {
        for await (const ev of real.streamChat(opts)) {
          // An empty report books a request that ended early (stopped, failed on the way, or without a report):
          // what its tools ran and cost is unknown, and it is counted as unknown, not left out.
          if (ev.type === 'usage' && opts.webSearch && tap.requests)
            tap.requests.push(
              Object.keys(ev.usage).length > 0
                ? lookupsIn(ev.usage as Record<string, unknown>)
                : { search: 0, fetch: 0, unread: 'the request ended without a usage report' }
            )
          yield ev
        }
        if (tap.answered) tap.answered.n += 1
      } catch (e) {
        // A request we stopped ourselves (a ceiling, a leg's clock) is not the provider's failure.
        if (tap.failures && (e as { code?: unknown })?.code !== 'aborted' && !opts.signal?.aborted)
          tap.failures.push(e)
        throw e
      }
    }
  }
})

/**
 * The provider turned the request away for good — the key, the account's credit or limit, the model's routing —
 * rather than failing it on the way (a dropped connection, a rate limit, a server fault). Every later request of
 * the series would meet the same answer. The research's own rule for when a narrower retry cannot help, plus
 * the statuses a key or account limit answers with.
 */
const refusal = (e: unknown): boolean =>
  !retryCanHelp(e) || [401, 402, 403].includes(Number((e as { status?: unknown })?.status))
const messageOf = (e: unknown): string => (e instanceof Error ? e.message : String(e))

/** Resolve the OpenRouter key the same way the app (and live-eval.test.ts) does. */
function ensureKey(): boolean {
  if (process.env.OPENROUTER_API_KEY?.trim()) return true
  const p = join(REPO, '.secrets', 'openrouter-key')
  if (existsSync(p)) {
    const v = readFileSync(p, 'utf-8').trim()
    if (v) {
      process.env.OPENROUTER_API_KEY = v
      return true
    }
  }
  return false
}

// --- One run --------------------------------------------------------------------------------------------------

interface RunRow extends RunRecord {
  requests: number
  findings?: number
  classes?: Record<string, number>
  probed?: number
  deadUrls?: string[]
  support?: SupportCheck[]
  accuracyParts?: PartScore[]
  note?: string
  detail?: unknown
  /** Requests of the research the provider failed on the way, the run scored all the same (as the app answers). */
  providerErrors?: string[]
}

const rows: RunRow[] = []
/** Research and judge, over every run so far. */
let spent = 0
/** Set once the provider refused the research: every later run would fail the same way, so none starts. */
let halted = ''

const usd4 = (n: number): number => Number(n.toFixed(4))

/**
 * Probe every unique source once (capped), let the judge read the carrying findings, tally the classes. The judge's
 * spend goes into the budget as it is billed; once the budget is spent, the findings not yet read are marked so,
 * and the citation gate of that run is not scored. A carrying finding without any page is listed as such.
 */
async function assess(sc: Scored): Promise<{
  judgeUsd: number
  support: SupportCheck[]
  probes: UrlProbe[]
  classes: Record<string, number>
}> {
  let judgeUsd = 0
  const probes = await Promise.all(sc.sources.slice(0, 8).map(probeUrl))
  const support: SupportCheck[] = []
  for (const f of sc.carrying) {
    if (!f.sources[0]) support.push({ claim: f.text, url: '', verdict: 'no_source' })
    else if (spent >= BUDGET_USD)
      support.push({ claim: f.text, url: f.sources[0], verdict: SKIPPED_FOR_BUDGET })
    else
      support.push(
        await supportCheck(f.text, f.sources[0], JUDGE, (usd) => {
          judgeUsd += usd
          spent += usd
        })
      )
  }
  const classes: Record<string, number> = {}
  for (const f of sc.findings) {
    const k = f.source_class ?? 'untagged'
    classes[k] = (classes[k] ?? 0) + 1
  }
  return { judgeUsd, support, probes, classes }
}

async function execute(s: Scenario, lookups: number, repeat: number): Promise<void> {
  const label = `${s.name} · cap ${lookups}${REPEAT > 1 ? ` · run ${repeat}/${REPEAT}` : ''}`
  const startedAt = Date.now()
  const stop = new AbortController()
  const tally = { usd: 0, requests: 0 }
  let stopped = ''
  const onCost = (_m: string, u: { cost?: number }): void => {
    tally.usd += u.cost ?? 0
    tally.requests += 1
    if (stopped) return
    if (tally.usd >= RUN_USD) stopped = `stopped at the run ceiling ($${RUN_USD})`
    else if (spent + tally.usd >= BUDGET_USD) stopped = `stopped at the budget ($${BUDGET_USD})`
    if (stopped) stop.abort()
  }
  const webRequests: WebRequest[] = []
  const failures: unknown[] = []
  const answered = { n: 0 }
  tap.requests = webRequests
  tap.failures = failures
  tap.answered = answered
  let scored: Scored | undefined
  let failure: unknown
  try {
    scored = await s.run({
      lookups,
      signal: stop.signal,
      onCost,
      onProgress: (n) => console.log(`[research-eval]   ${n}`)
    })
  } catch (e) {
    failure = e
  } finally {
    tap.requests = null
    tap.failures = null
    tap.answered = null
  }
  // What ran and what it cost, from the generation records: read while the judge reads, awaited before the record.
  const records = readRecords(webRequests, process.env.OPENROUTER_API_KEY ?? '')
  spent += tally.usd
  const base = {
    scenario: s.name,
    lookups,
    repeat,
    usd: usd4(tally.usd),
    requests: tally.requests,
    webRequests
  }
  // A run cut short by our own ceiling, turned away by the provider, or without a single reply is neither a
  // pass nor a miss of any gate: reported, not scored. The research answers a failed request with honest
  // "research failed" parts, and scoring those would put the key's limit or the outage into the hit rates as
  // zeros. Only our own ceiling passes quietly; the rest fail the run, and a refusal ends the series.
  const refused = failures.find(refusal)
  const unanswered = !refused && failures.length > 0 && answered.n === 0
  if (stopped || refused || unanswered || !scored) {
    const error =
      stopped ||
      (refused
        ? `the provider refused: ${messageOf(refused)}`
        : unanswered
          ? `no request got a reply (${failures.length} failed): ${messageOf(failures[0])}`
          : `failed: ${messageOf(failure)}`)
    const ms = Date.now() - startedAt
    await records
    // The cap is judged from the provider's records, whatever came back: a run stopped at its ceiling may be the
    // very one that ran past the cap.
    const cap = capGate(webRequests, lookups)
    rows.push({ ...base, ms, judgeUsd: 0, gates: [cap], error })
    console.log(
      `[research-eval] ${label}: ${error} after $${base.usd}, ${feeText(webRequests, base.usd)}` +
        (cap.ok === false ? ` — missed ${cap.id}: ${cap.label}` : '')
    )
    if (refused) {
      halted = error
      throw new Error(`${error} — the runs after this one are skipped`)
    }
    if (unanswered) throw new Error(error)
    if (!stopped) throw failure
    expect(cap.ok === false ? [`${cap.id}: ${cap.label}`] : [], 'integrity gates missed').toEqual([])
    return
  }
  const a = await assess(scored)
  // The run's time is the research's and the judge's; the records only finish beside them.
  const ms = Date.now() - startedAt
  await records
  const dead = a.probes.filter((p) => !p.alive).map((p) => p.url)
  const gates = [
    ...scored.gates,
    gate(
      'integrity',
      'alive',
      'not every probed source is dead',
      a.probes.length ? dead.length < a.probes.length : null
    ),
    citationGate(a.support.map((x) => x.verdict)),
    capGate(webRequests, lookups)
  ]
  const row: RunRow = {
    ...base,
    ms,
    judgeUsd: usd4(a.judgeUsd),
    gates,
    ...(scored.accuracy ? { accuracy: scored.accuracy.score, accuracyParts: scored.accuracy.parts } : {}),
    findings: scored.findings.length,
    classes: a.classes,
    probed: a.probes.length,
    deadUrls: dead,
    support: a.support,
    note: scored.note,
    detail: scored.detail,
    ...(failures.length ? { providerErrors: failures.slice(0, 5).map(messageOf) } : {})
  }
  rows.push(row)
  const missed = gates.filter((g) => g.ok === false).map((g) => g.id)
  const judged = gates.filter((g) => g.ok !== null).length
  console.log(
    `[research-eval] ${label}: ` +
      (row.accuracy !== undefined ? `accuracy ${row.accuracy} · ` : '') +
      `gates ${judged - missed.length}/${judged} met${missed.length ? ` (missed: ${missed.join(', ')})` : ''} · ` +
      `${row.findings} finding(s), classes ${JSON.stringify(a.classes)}, ${dead.length}/${a.probes.length} probed URLs dead · ` +
      `support [${a.support.map((x) => x.verdict).join(', ') || 'none checked'}] · ` +
      `$${row.usd} in ${row.requests} request(s), ${lookupsText(webRequests)}, ${feeText(webRequests, row.usd)}, ` +
      `${Math.round(row.ms / 1000)} s` +
      (failures.length
        ? `\n                 ${failures.length} request(s) failed: ${messageOf(failures[0])}`
        : '') +
      (scored.note ? `\n                 note: ${scored.note}` : '')
  )
  const broken = gates
    .filter((g) => g.kind === 'integrity' && g.ok === false)
    .map((g) => `${g.id}: ${g.label}`)
  expect(broken, 'integrity gates missed').toEqual([])
}

const selected = (name: string): boolean => !ONLY.length || ONLY.some((o) => name.toLowerCase().includes(o))

describe.skipIf(!LIVE)('research evals', () => {
  it('has a key', () => {
    expect(ensureKey(), 'No OpenRouter key (env OPENROUTER_API_KEY or .secrets/openrouter-key).').toBe(true)
  })

  afterAll(() => {
    if (!rows.length) return
    const summary = summarise(rows)
    console.log(
      `\n[research-eval] model=${MODEL} effort=${EFFORT ?? "the row's"} judge=${JUDGE} caps ${LOOKUPS.join(', ')} × ${REPEAT} — ` +
        `${rows.length} run(s), $${spent.toFixed(4)} of the $${BUDGET_USD} budget`
    )
    for (const s of summary) {
      console.log(
        `[research-eval] ${s.scenario} · cap ${s.lookups}: ${s.runs} run(s)` +
          (s.errors ? `, ${s.errors} not scored` : '') +
          (s.accuracy ? `, accuracy ${s.accuracy.mean} (${s.accuracy.min}–${s.accuracy.max})` : '') +
          `, $${s.usdMean}/run, ${Math.round(s.msMedian / 1000)} s, ${lookupsText(s)}` +
          (s.lookups > 0 ? `, at the cap ${s.atCap.requests}/${s.atCap.of}` : '') +
          (s.fee ? `, search fees $${s.fee.usdMean}/run (${Math.round(s.fee.share * 100)} %)` : '') +
          (s.records.read < s.records.of ? `, generation records ${s.records.read}/${s.records.of}` : '')
      )
      console.log(
        '                 ' +
          s.gates.map((g) => `${g.kind} ${g.id} ${g.of ? `${g.hits}/${g.of}` : 'n/a'}`).join(' · ')
      )
    }
    mkdirSync(REPORT_DIR, { recursive: true })
    const out = join(REPORT_DIR, 'research-last-run.json')
    writeFileSync(
      out,
      JSON.stringify(
        {
          model: MODEL,
          ...(EFFORT ? { effort: EFFORT } : {}),
          judge: JUDGE,
          lookups: LOOKUPS,
          repeat: REPEAT,
          budgetUsd: BUDGET_USD,
          spentUsd: usd4(spent),
          at: new Date().toISOString(),
          summary,
          runs: rows
        },
        null,
        2
      )
    )
    console.log(`[research-eval] detail written to ${out}`)
  })

  // Repeat outermost, the caps innermost: runs of the variants under comparison sit next to each other in time,
  // and a budget that runs out leaves every cap with nearly as many runs as the others, not one cap without any.
  for (let repeat = 1; repeat <= REPEAT; repeat++)
    for (const s of scenarios(MODEL).filter((x) => selected(x.name)))
      for (const cap of LOOKUPS)
        it(`${s.name} · cap ${cap}${REPEAT > 1 ? ` · run ${repeat}/${REPEAT}` : ''} — ${s.title}`, async (ctx) => {
          if (halted) ctx.skip(halted)
          if (spent >= BUDGET_USD) ctx.skip(`the budget of $${BUDGET_USD} is spent`)
          await execute(s, cap, repeat)
        }, 900_000)
})
