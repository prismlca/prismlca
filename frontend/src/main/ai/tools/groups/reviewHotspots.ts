/**
 * The HOTSPOTS section of the review dossier: what the result is made of, written for a reader. First the
 * inputs this model takes from other databases, the biggest first; then the supply chain behind them as an
 * indented tree.
 *
 * The contribution tree arrives as the app draws it: codes, uids, classification tables, and branches in the
 * order the inputs were entered. Cut at a length, that kept whatever was entered first, down to its background,
 * and lost the biggest input in half of the models measured. So a section that is too long gives up its
 * smallest shares, never its end, and says up to which share.
 */

/** The section stays below this. A usual model needs about a quarter of it. */
const SECTION_CHARS = 25_000
/** What the inputs may take of it, so that a model with very many of them still shows its tree. */
const INPUT_CHARS = 15_000

interface Node {
  db?: string
  n?: string
  g?: string
  a?: number
  u?: string
  imp?: number
  /** Uid of the exchange this node was reached by, on the inputs of the model's own processes. */
  x?: string
  ch?: Node[]
}

/** One printable line and the share (0–1, unsigned) that decides whether it stays. */
interface Line {
  text: string
  weight: number
}

/** Four significant figures: enough to redo a sum with. */
const fig = (v: unknown): string =>
  typeof v === 'number' && Number.isFinite(v) ? String(Number(v.toPrecision(4))) : '?'

const percent = (share: number): string => `${(share * 100).toFixed(1)} %`

const named = (name: unknown, location: unknown): string =>
  `${name ?? '?'}${location ? ` [${location}]` : ''}`

/** The biggest lines that fit into `room`, in their given order, and the share no dropped one exceeds. */
function fit(lines: Line[], room: number): { kept: Line[]; atMost: string } {
  let used = 0
  // Among equals the order stays, so a tree line is never kept without the one above it.
  const bySize = [...lines].sort((x, y) => y.weight - x.weight)
  const first = bySize.findIndex((l) => (used += l.text.length + 1) > room)
  if (first < 0) return { kept: lines, atMost: '' }
  const kept = new Set(bySize.slice(0, first))
  // Rounded up, so that it holds for every line dropped.
  const atMost = `${(Math.ceil(bySize[first].weight * 1000) / 10).toFixed(1)} %`
  return { kept: lines.filter((l) => kept.has(l)), atMost }
}

/** What the shares are parts of: the total, or — when burdens and credits cancel out — the biggest single
 *  contribution, so that what cancels stays visible. */
function shareBase(tree: Node, total: number, exact: Record<string, number>): number {
  if (total) return total
  let base = 0
  const walk = (n: Node): void => {
    base = Math.max(base, Math.abs(n.imp ?? 0))
    n.ch?.forEach(walk)
  }
  walk(tree)
  return Math.max(base, ...Object.values(exact).map((v) => Math.abs(v)))
}

/** Every input the model's processes take from another database, once per exchange, biggest first. */
function inputLines(tree: Node, db: string, base: number, exact: Record<string, number>, activities: any[]) {
  const rows = new Map<string, { node: Node; user: string; imp: number; amount: number }>()
  const walk = (n: Node, path: string): void => {
    for (const [i, c] of (n.ch ?? []).entries()) {
      if (n.db === db && c.db !== db) {
        const key = c.x ?? `${path}.${i}`
        const row = rows.get(key) ?? { node: c, user: n.n ?? '?', imp: 0, amount: 0 }
        row.imp += c.imp ?? 0
        row.amount += c.a ?? 0
        rows.set(key, row)
      }
      walk(c, `${path}.${i}`)
    }
  }
  walk(tree, '')

  const share = (imp: number): number => imp / base
  const lines: Line[] = []
  for (const [uid, row] of rows) {
    // The tree leaves out the visits below its cutoff; the exact figure has them all, and the amount
    // grows with it, because both are proportional.
    const imp = exact[uid] ?? row.imp
    const amount = row.imp ? row.amount * (imp / row.imp) : row.amount
    lines.push({
      text:
        `- ${percent(share(imp))} | ${fig(imp)} | ${fig(amount)} ${row.node.u ?? ''} | ` +
        `${named(row.node.n, row.node.g)} | in: ${row.user}`,
      weight: Math.abs(share(imp))
    })
  }

  // What the tree does not reach: small inputs, and now and then a big one (a credit booked as a
  // substitution, an input past the depth limit). The big ones are listed by name.
  const rest = new Map(Object.entries(exact).filter(([uid, imp]) => !rows.has(uid) && imp))
  for (const a of activities)
    for (const e of Array.isArray(a?.exchanges) ? a.exchanges : []) {
      const imp = rest.get(e?.uid)
      if (imp === undefined || Math.abs(share(imp)) < 0.01) continue
      rest.delete(e.uid)
      lines.push({
        text:
          `- ${percent(share(imp))} | ${fig(imp)} | amount: see the process list | ` +
          `${named(e.input?.name, e.input?.location)} | in: ${a.name}`,
        weight: Math.abs(share(imp))
      })
    }
  lines.sort((x, y) => y.weight - x.weight)
  return { lines, rest: [...rest.values()].map(share) }
}

/** The tree, one indented line per node, the biggest branch first. A line weighs as much as the biggest one
 *  under it: dropping light lines never leaves a branch hanging, and a burden and a credit that cancel in
 *  their parent do not hide under it. */
function treeLines(n: Node, db: string, base: number, depth = 0): Line[] {
  const share = (n.imp ?? 0) / base
  const branches = (n.ch ?? [])
    .map((c) => treeLines(c, db, base, depth + 1))
    .sort((x, y) => y[0].weight - x[0].weight)
  const text =
    `${' '.repeat(depth)}${percent(share)} | ${fig(n.a)} ${n.u ?? ''} | ` +
    `${n.db === db ? '* ' : ''}${named(n.n, n.g)}`
  return [{ text, weight: Math.max(Math.abs(share), branches[0]?.[0].weight ?? 0) }, ...branches.flat()]
}

/** The section and what it had to leave out (for GAPS), or '' when there is no tree to write down. */
export function hotspotsSection(
  contribution: unknown,
  db: string,
  activities: unknown
): { text: string; gaps: string[] } {
  const { tree, meta } = (contribution ?? {}) as { tree?: Node; meta?: any }
  if (!tree || typeof tree !== 'object') return { text: '', gaps: [] }
  const total = typeof meta?.total === 'number' ? meta.total : (tree.imp ?? 0)
  const unit = meta?.unit ?? ''
  const head =
    `HOTSPOTS: ${Array.isArray(meta?.method) ? meta.method.join(' | ') : 'impact'}, total ${fig(total)} ${unit} ` +
    `for ${fig(tree.a)} ${tree.u ?? ''} of ${named(tree.n, tree.g)}.`
  const exact: Record<string, number> = meta?.inputs ?? {}
  const base = shareBase(tree, total, exact)
  if (!base) return { text: `${head} Nothing in the model contributes to it.`, gaps: [] }
  const whole = total ? 'the result' : 'the biggest contribution'
  const basis = total
    ? 'Shares are parts of this total; a credit has the opposite sign.'
    : `Burdens and credits cancel out, so shares are given of the biggest single contribution, ${fig(base)} ${unit}.`

  const acts = Array.isArray(activities) ? activities : ((activities as any)?.activities ?? [])
  const { lines, rest } = inputLines(tree, db, base, exact, acts)
  const inputs = fit(lines, INPUT_CHARS)
  const inputText = inputs.kept.map((l) => l.text).join('\n')
  const all = treeLines(tree, db, base)
  const branches = fit(all, SECTION_CHARS - 2_000 - inputText.length)

  const cutoff = `${(meta?.cutoff ?? 0.01) * 100} %`
  const gaps: string[] = []
  const left = (what: string, of: Line[], f: { kept: Line[]; atMost: string }): string => {
    if (!f.atMost) return ''
    const said = `${of.length - f.kept.length} of ${of.length} ${what} left out for length, each at most ${f.atMost} of ${whole}`
    gaps.push(`hotspots: ${said}`)
    return `\n(${said})`
  }
  const own = typeof meta?.foreground_direct === 'number' ? meta.foreground_direct / base : 0
  const text = [
    `${head} ${basis} Amounts are what this total takes, ` + 'not the amounts entered per process.',
    'INPUTS OF THIS MODEL FROM OTHER DATABASES, biggest first (share | impact | amount | dataset | the ' +
      `process of this model that uses it):\n${inputText || (lines.length ? '(left out for length)' : `(none reaches ${cutoff} of ${whole})`)}` +
      left('inputs', lines, inputs),
    rest.length
      ? `Not listed: ${rest.length} more such inputs, together ${percent(rest.reduce((s, v) => s + v, 0))} of ` +
        `${whole}, the biggest ${percent(rest.reduce((m, v) => (Math.abs(v) > Math.abs(m) ? v : m), 0))}.`
      : '',
    own ? `Emitted by this model's own processes: ${percent(own)}.` : '',
    `WHERE IT ARISES, the supply chain down to ${cutoff} of ${whole} and ${meta?.max_depth ?? 6} levels deep, the biggest branch first ` +
      '(share including everything below it | amount | process; * = a process of this model):\n' +
      branches.kept.map((l) => l.text).join('\n') +
      left('lines of the supply chain', all, branches),
    // Absence here is not absence. Saying so is the difference between "the packaging is missing" and "the
    // packaging is under 1 % — worth a look at the mass estimate".
    'That an input or process is not listed here does not show that it is missing from the model: these lists ' +
      'hold only what carries a visible share. Look it up in the process list before you report it as missing.'
  ]
  return { text: text.filter(Boolean).join('\n'), gaps }
}
