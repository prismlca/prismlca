import { readdirSync, readFileSync } from 'node:fs'
import { join, posix } from 'node:path'
import { describe, expect, it } from 'vitest'

/**
 * The fence around the orchestration mode, on the frontend side (the backend has its own:
 * backend/tests/test_orchestration_fence.py).
 *
 * The mode must stay removable: switched off, emptied, or taken out with its folders. So nothing outside
 * its places imports from them except the files listed here — each one a docking point that goes
 * with it. A new docking point is a visible line in this list, in the same diff that needs it.
 *
 * And the mode talks to the backend through its own routes, plus a few lists it reads — except its batch
 * run, which builds models and so has to call the core: create or copy the model, prefill its study, open
 * its chat, write an assumption into a comment, read what the gates check. Those doors are all in one file
 * (main/orchestration/coreCalls.ts), each listed below with its method and reason. The run takes them only
 * with the mode switched on and while it holds the workspace reservation; switching the mode off stops it
 * before it writes again, so "switching the mode off leaves every model untouched" still holds from then on.
 *
 * One more file names core routes without calling them: the guard on a batch worker's transport
 * (main/orchestration/blockGuard.ts) recognizes the worker's own writes that replace a comment or a
 * description, and keeps the assumption blocks in them. Those routes are listed below as watched.
 */
const SRC = __dirname

/** The mode's own places, relative to src/: its main-process and page folders, its shared types and its
 *  stylesheet. */
const PLACES = [
  'main/orchestration/',
  'renderer/src/views/orchestration/',
  'shared/orchestration.ts',
  'renderer/src/styles/orchestration.css'
]

/** Files outside the places that may import from them, and why. */
const ALLOWLIST: Record<string, string> = {
  'main/ai/index.ts':
    'registers the IPC handlers and counts a classification run, a batch run and a pre-check as work',
  'main/ai/chatTurn.ts':
    'tells the chat, before each turn, that a change marks its accepted model outdated (modelStanding.ts)',
  'main/ipc/mcp.ts':
    'tells an external agent where its model stands, in its orientation and get_current_model (modelStanding.ts)',
  'main/settingsMirror.ts': 'switching the mode off aborts its requests in flight',
  'preload/index.ts': 'the bridge to the classification run and the mapping proposal',
  'renderer/src/Workbench.tsx':
    'shows the page, and above the canvas the bar that says a change marks an accepted model outdated',
  'renderer/src/views/Settings.tsx': 'the switch and "Remove orchestration data" on the General page',
  'renderer/src/index.css': 'the stylesheet'
}

/** Backend routes the mode may call besides its own, all read with GET. */
const READS = ['/api/v1/databases', '/api/v1/lcia/families', '/api/v1/ai/skills']

/** The one file a batch run calls the core from. */
const CORE_FILE = 'main/orchestration/coreCalls.ts'

/** The core routes a batch run calls (method and path up to the first interpolation or query), and why. */
const CORE_CALLS: Record<string, string> = {
  'POST /api/v1/reservation/acquire': 'the run takes the workspace before its first task',
  'POST /api/v1/reservation/release': 'and gives it back when its work has settled',
  'POST /api/v1/reservation/chats': 'the chat a task works in cannot be deleted while it works',
  'POST /api/v1/reservation/hand-over':
    'a product taken over is the person’s to edit while the run works on the others',
  'GET /api/v1/databases': 'a free name for a new model; which databases are backgrounds (the profile gate)',
  'GET /api/v1/databases/born/': 'after an interruption, the model this task created, by its birth id',
  'POST /api/v1/databases/foreground': 'providing a task’s model (journaled, with a birth id)',
  'POST /api/v1/databases/foreground/duplicate':
    'a follower’s model starts as a copy of a released model of its family (journaled, with a birth id)',
  'POST /api/v1/databases/foreground/delete':
    'a copy the run made and found half made is removed and made again; a model whose product a worker reports in the wrong family is removed before it waits for a person (wrongFamily.ts)',
  'GET /api/v1/databases/folders': 'the model list’s folders, to find the portfolio’s among them',
  'POST /api/v1/databases/folders':
    'the portfolio’s folder, made when a run creates the portfolio’s first model',
  'POST /api/v1/databases/folders/assign': 'a model the run created is filed in its portfolio’s folder',
  'GET /api/v1/databases/copy-map':
    'which code of the copy is which of its original, for the inherited assumptions',
  'GET /api/v1/study/comparison-brief': 'what a follower reads about the released model it learns from',
  'POST /api/v1/study': 'the new model’s study, prefilled from the profile; a work order’s study step',
  'GET /api/v1/study': 'the profile gate reads the study',
  'POST /api/v1/ai/chats/': 'the chat a task works in',
  'GET /api/v1/ai/chats/': 'its messages, the history the next attempt carries',
  'GET /api/v1/model/reference/': 'the reference gate',
  'GET /api/v1/model/health/': 'the health gate',
  'POST /api/v1/calc/lcia': 'the computed gate: every method of the profile gives a result (a read)',
  'POST /api/v1/calc/contribution':
    'the share of the lead result each standing assumption’s input carries, for the review priority (a read)',
  'POST /api/v1/calc/sensitivity/tornado':
    'the share of the lead result each standing parameter assumption carries, for the review priority (the model is put back)',
  'GET /api/v1/provenance/review':
    'whether the worker’s chat has reviewed its model yet, before the copied texts are shown',
  'GET /api/v1/provenance/review/': 'the review gate reads the review’s evidence',
  'POST /api/v1/model/fingerprint': 'the review gate compares the reviewed state with the model now (a read)',
  'GET /api/v1/model/audit': 'what an interrupted attempt changed, for the next one',
  'GET /api/v1/model/graph/': 'the model now, for the next attempt; the profile and assumption gates',
  'GET /api/v1/params': 'parameters, for the same',
  'GET /api/v1/model/activity': 'the comment an assumption is merged into, and the assumption gate',
  'POST /api/v1/model/exchanges/comment': 'an assumption’s block in an exchange comment (assume, on the bus)',
  'POST /api/v1/model/activities/fields': 'an assumption’s block in a process comment (assume, on the bus)',
  'POST /api/v1/params':
    'an assumption’s block in a parameter description (assume, on the bus); a work order’s parameter step',
  'POST /api/v1/model/exchanges/input':
    'a work order’s step that replaces a supplier (journaled, on the bus)',
  'POST /api/v1/model/exchanges/amount': 'a work order’s step that sets an amount (journaled, on the bus)',
  'POST /api/v1/params/exchange-formula':
    'a work order’s step that sets an amount’s formula (journaled, on the bus)',
  'POST /api/v1/model/tags': 'a work order’s step that adds a tag (journaled, on the bus)',
  'POST /api/v1/model/empty':
    'a follower’s copy that does not fit its product is emptied in place, to be built anew (discardCopy.ts)',
  'POST /api/v1/model/restore':
    'a person puts a model back from the backup a work order took (in place, refused when the model moved on)'
}

/** The file that recognizes a batch worker's own writes, and the core routes it watches (not calls), and why. */
const WATCH_FILE = 'main/orchestration/blockGuard.ts'
const WATCHED: Record<string, string> = {
  '/api/v1/model/activities/fields': 'a process comment the worker rewrites keeps its assumption blocks',
  '/api/v1/model/exchanges/comment': 'an exchange comment the worker rewrites, the same',
  '/api/v1/params': 'a parameter description the worker rewrites, the same',
  '/api/v1/params/bulk': 'parameter descriptions the worker rewrites in one batch, the same'
}

/** Every backend call of a file: method (when named right before the path) and path, up to the first
 *  interpolation or query. */
function routes(text: string): Array<{ method: string | null; route: string }> {
  return [...text.matchAll(/['"`](\/api\/v1\/[^'"`?$]*)/g)].map((m) => {
    const before = text.slice(Math.max(0, m.index - 40), m.index)
    return { method: /'([A-Z]+)'\s*,\s*$/.exec(before)?.[1] ?? null, route: m[1] }
  })
}

function files(): string[] {
  const out: string[] = []
  for (const entry of readdirSync(SRC, { recursive: true, withFileTypes: true })) {
    if (!entry.isFile()) continue
    const path = join(entry.parentPath, entry.name)
      .slice(SRC.length + 1)
      .split('\\')
      .join('/')
    if (path.includes('node_modules/')) continue
    if (/\.(tsx?|css)$/.test(path) && !/\.test\.tsx?$/.test(path)) out.push(path)
  }
  return out
}

const inPlace = (path: string): boolean =>
  PLACES.some((p) => (p.endsWith('/') ? path.startsWith(p) : path === p || path === p.replace(/\.tsx?$/, '')))

/** The src-relative targets of a file's relative imports (TS `from`/`import()`, CSS `@import`). */
function imports(path: string): string[] {
  const text = readFileSync(join(SRC, path), 'utf8')
  const specs = [
    ...text.matchAll(/(?:from|import)\s*\(?\s*['"](\.{1,2}\/[^'"]+)['"]/g),
    ...text.matchAll(/@import\s+['"](\.{1,2}\/[^'"]+)['"]/g)
  ].map((m) => m[1])
  return specs.map((s) => posix.normalize(posix.join(posix.dirname(path), s)))
}

const all = files()

describe('the orchestration fence', () => {
  it('looks at the real tree', () => {
    expect(all.length).toBeGreaterThan(300)
    expect(all.some((p) => p.startsWith('renderer/src/views/orchestration/'))).toBe(true)
  })

  it('only the allowlist imports from the orchestration places', () => {
    const offenders = all.filter((p) => !inPlace(p) && !(p in ALLOWLIST) && imports(p).some(inPlace))
    expect(
      offenders,
      `${offenders.join(', ')} import from the orchestration mode. The core must not depend on it (it has to ` +
        'stay removable). If this is a docking point that goes with the mode, add the file to ALLOWLIST here ' +
        'with the reason; otherwise move the code into one of its folders.'
    ).toEqual([])
  })

  it('every allowlist entry still exists and still docks', () => {
    for (const p of Object.keys(ALLOWLIST)) {
      expect(all, `${p} is on the allowlist but gone — take it off.`).toContain(p)
      expect(imports(p).some(inPlace), `${p} no longer imports the mode — take it off the allowlist.`).toBe(
        true
      )
    }
  })

  it('the mode calls only its own backend routes, a few lists it reads, and the batch run’s listed doors', () => {
    const stray: string[] = []
    for (const p of all.filter(inPlace)) {
      const text = readFileSync(join(SRC, p), 'utf8')
      for (const { method, route } of routes(text)) {
        if (route.startsWith('/api/v1/orchestration')) continue
        // A read must be a GET: the call names its method right before the path.
        if (READS.includes(route) && method === 'GET') continue
        if (p === CORE_FILE && `${method} ${route}` in CORE_CALLS) continue
        // Watched, not called: the path is compared, never sent from here.
        if (p === WATCH_FILE && method === null && route in WATCHED) continue
        stray.push(`${p}: ${method ?? '?'} ${route}`)
      }
    }
    expect(
      stray,
      `The orchestration mode calls routes outside /api/v1/orchestration: ${stray.join('; ')}. Its data has its ` +
        'own routes. A list it only reads goes on READS here, called with GET; a core route the batch run needs ' +
        `goes into ${CORE_FILE} and onto CORE_CALLS here, with its method and the reason.`
    ).toEqual([])
  })

  it('every watched route is still watched', () => {
    const named = new Set(routes(readFileSync(join(SRC, WATCH_FILE), 'utf8')).map((r) => r.route))
    for (const route of Object.keys(WATCHED))
      expect(
        named.has(route),
        `${route} is on WATCHED but ${WATCH_FILE} no longer names it — take it off.`
      ).toBe(true)
  })

  it('every listed core door is still called', () => {
    const called = new Set(
      routes(readFileSync(join(SRC, CORE_FILE), 'utf8')).map((r) => `${r.method} ${r.route}`)
    )
    for (const door of Object.keys(CORE_CALLS))
      expect(
        called.has(door),
        `${door} is on CORE_CALLS but ${CORE_FILE} no longer calls it — take it off.`
      ).toBe(true)
  })
})
