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
 * And the mode talks to the backend only through its own routes, plus a few lists it reads: the
 * orchestration routes never write a model, and a write to any other route from these folders would
 * break "switching the mode off leaves every model untouched".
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
  'main/ai/index.ts': 'registers the IPC handlers and counts a classification run as work',
  'main/settingsMirror.ts': 'switching the mode off aborts its requests in flight',
  'preload/index.ts': 'the bridge to the classification run and the mapping proposal',
  'renderer/src/Workbench.tsx': 'shows the page',
  'renderer/src/views/Settings.tsx': 'the switch and "Remove orchestration data" on the General page',
  'renderer/src/index.css': 'the stylesheet'
}

/** Backend routes the mode may call besides its own, all read with GET. */
const READS = ['/api/v1/databases', '/api/v1/lcia/families', '/api/v1/ai/skills']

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

  it('the mode calls only its own backend routes, and a few lists it reads', () => {
    const stray: string[] = []
    for (const p of all.filter(inPlace)) {
      const text = readFileSync(join(SRC, p), 'utf8')
      for (const m of text.matchAll(/['"`](\/api\/v1\/[^'"`?$]*)/g)) {
        const route = m[1]
        if (route.startsWith('/api/v1/orchestration')) continue
        if (READS.some((r) => route === r)) {
          // A read must be a GET: the call names its method right before the path.
          const before = text.slice(Math.max(0, m.index - 40), m.index)
          if (/'GET'\s*,\s*$/.test(before)) continue
        }
        stray.push(`${p}: ${route}`)
      }
    }
    expect(
      stray,
      `The orchestration mode calls routes outside /api/v1/orchestration: ${stray.join('; ')}. Its data has its ` +
        'own routes, and it must never write a model. A list it only reads goes on READS here, called with GET.'
    ).toEqual([])
  })
})
