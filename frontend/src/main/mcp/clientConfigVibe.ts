/**
 * Mistral Vibe's configuration file (`config.toml` in the Vibe home): our server as one element of its
 * `[[mcp_servers]]` array of tables. Responsible for that format alone — the snippet, the merge and the
 * "configured" check. Vibe Desktop's local Code sessions, the Vibe CLI and its VS Code extension read the
 * same file.
 *
 * What Vibe does with an entry shapes ours (vibe/core/config/models.py and vibe_schema.py):
 * - a `command` written as one string is split at spaces, so a program under `C:\Users\First Last\`
 *   would fall apart — the command goes in as a one-element list, which Vibe takes as it stands;
 * - names are compared after Vibe's own normalisation, and two servers with one name make the whole
 *   file invalid — the merge leaves exactly one of ours;
 * - keys Vibe writes into an entry itself (`disabled`, `disabled_tools`, …) are the user's choices and
 *   survive a reconfigure.
 */
import { parse as parseToml } from 'smol-toml'

import {
  BRIDGE_STARTUP_TIMEOUT_SEC,
  BRIDGE_TOOL_TIMEOUT_SEC,
  multilineStateAfter,
  SERVER_KEY,
  tomlString,
  type BridgeCommand,
  type MultilineDelimiter
} from './clientConfig'

type Table = Record<string, unknown>

/** The name as Vibe compares it: anything but letters, digits, `_` and `-` becomes `_`, and leading or
 *  trailing `_`/`-` go. */
export function vibeServerName(value: unknown): string {
  return typeof value === 'string'
    ? value
        .replace(/[^a-zA-Z0-9_-]/g, '_')
        .replace(/^[_-]+|[_-]+$/g, '')
        .slice(0, 256)
    : ''
}

/** Our entry as Vibe will read it. Its keys are the ones a reconfigure owns; every other key stays. */
function ourEntry(cmd: BridgeCommand): Table {
  const env = cmd.env ?? {}
  return {
    name: SERVER_KEY,
    transport: 'stdio',
    command: [cmd.command],
    args: cmd.args,
    ...(Object.keys(env).length ? { env } : {}),
    startup_timeout_sec: BRIDGE_STARTUP_TIMEOUT_SEC,
    tool_timeout_sec: BRIDGE_TOOL_TIMEOUT_SEC
  }
}

const BARE_KEY = /^[A-Za-z0-9_-]+$/

function tomlKey(k: string): string {
  return BARE_KEY.test(k) ? k : tomlString(k)
}

/** A value as TOML text on one line — inline tables for tables, so it stays inside our block. */
function tomlValue(v: unknown, key: string): string {
  if (typeof v === 'string') return tomlString(v)
  if (typeof v === 'boolean' || typeof v === 'bigint') return String(v)
  if (typeof v === 'number') {
    if (Number.isNaN(v)) return 'nan'
    if (!Number.isFinite(v)) return v > 0 ? 'inf' : '-inf'
    return String(v)
  }
  if (Array.isArray(v)) return `[${v.map((x) => tomlValue(x, key)).join(', ')}]`
  if (v && typeof v === 'object' && [Object.prototype, null].includes(Object.getPrototypeOf(v)))
    return `{ ${Object.entries(v as Table)
      .map(([k, x]) => `${tomlKey(k)} = ${tomlValue(x, key)}`)
      .join(', ')} }`
  // A date or anything else this writer does not spell: refuse rather than guess.
  throw new Error(
    `The value of "${key}" in the PrismLCA entry cannot be carried over; edit the file by hand.`
  )
}

function entryBlock(entry: Table): string {
  return [
    '[[mcp_servers]]',
    ...Object.entries(entry).map(([k, v]) => `${tomlKey(k)} = ${tomlValue(v, k)}`),
    ''
  ].join('\n')
}

/** The block to paste at the end of `config.toml`. */
export function vibeSnippet(cmd: BridgeCommand): string {
  return entryBlock(ourEntry(cmd))
}

/** `[[mcp_servers]]`, spaces and a quoted key allowed, a trailing comment too. */
const ARRAY_HEADER = /^\s*\[\[\s*(?:mcp_servers|"mcp_servers"|'mcp_servers')\s*\]\]\s*(?:#.*)?$/
/** A table under the current element: `[mcp_servers.env]`, `[[mcp_servers.x]]`. */
const ELEMENT_SUB_HEADER = /^\s*\[\[?\s*(?:mcp_servers|"mcp_servers"|'mcp_servers')\s*\./
const ANY_HEADER = /^\s*\[/
/** `mcp_servers = []` at the top of the file: no servers, but TOML would refuse a `[[mcp_servers]]` after it. */
const EMPTY_INLINE = /^\s*(?:mcp_servers|"mcp_servers"|'mcp_servers')\s*=\s*\[\s*\]\s*(?:#.*)?$/

interface Layout {
  /** Per `[[mcp_servers]]` element in file order: its first line and the line after its last. */
  blocks: Array<{ start: number; end: number }>
  /** The line of a root-level `mcp_servers = []`, or -1. */
  emptyInline: number
}

const BLANK_OR_COMMENT = /^\s*(?:#.*)?$/

/** The line without the `\r` of a Windows line ending, which `.` in the patterns above would not take. */
const bare = (line: string): string => (line.endsWith('\r') ? line.slice(0, -1) : line)

/**
 * Where the elements sit in the file, judged line by line outside multi-line strings. An element runs
 * from its header through its sub-tables; blank lines and comments just before the next header belong
 * to what follows, not to the element.
 */
function layout(lines: string[]): Layout {
  const blocks: Layout['blocks'] = []
  let emptyInline = -1
  let inString: MultilineDelimiter | null = null
  let sawHeader = false
  let open = -1
  const close = (next: number): void => {
    let end = next
    while (end - 1 > open && BLANK_OR_COMMENT.test(bare(lines[end - 1]))) end--
    blocks.push({ start: open, end })
    open = -1
  }
  lines.forEach((raw, i) => {
    const line = bare(raw)
    const outside = inString === null
    inString = multilineStateAfter(line, inString)
    if (!outside) return
    if (ANY_HEADER.test(line)) {
      sawHeader = true
      if (ARRAY_HEADER.test(line)) {
        if (open >= 0) close(i)
        open = i
      } else if (open >= 0 && !ELEMENT_SUB_HEADER.test(line)) close(i)
    } else if (!sawHeader && emptyInline < 0 && EMPTY_INLINE.test(line)) emptyInline = i
  })
  if (open >= 0) close(lines.length)
  return { blocks, emptyInline }
}

function parseDoc(text: string, what: string): Table {
  if (!text.trim()) return {}
  try {
    return parseToml(text) as Table
  } catch (e) {
    throw new Error(`${what} is not valid TOML: ${e instanceof Error ? e.message : String(e)}`)
  }
}

/** The servers list as Vibe would read it, or null when the file has none. */
function serversOf(doc: Table): unknown[] | null {
  const servers = doc.mcp_servers
  if (servers === undefined) return null
  if (!Array.isArray(servers))
    throw new Error('mcp_servers in this file is not a list; edit the file by hand.')
  return servers
}

/** How to reach a remote server: meaningless for ours, which is started over stdio, so a reconfigure
 *  drops them from an entry that pointed at a URL before. */
const REMOTE_KEYS = new Set(['url', 'headers', 'api_key_env', 'api_key_header', 'api_key_format', 'auth'])

const isOurs = (s: unknown): boolean =>
  !!s && typeof s === 'object' && vibeServerName((s as Table).name) === SERVER_KEY

/**
 * The file with our entry set and everything else as it was. A missing or empty file becomes a file
 * with only our entry. An entry of ours (by Vibe's notion of the name) is rebuilt in place from our keys
 * plus whatever else it carried; further entries of that name, which would make the file invalid, go.
 * Otherwise the entry is appended. TOML is edited as lines, so comments and order outside our entry
 * survive, and so do Windows line endings; a file whose servers are written inline
 * (`mcp_servers = [{ … }]`) is refused.
 */
export function mergeVibeToml(existing: string | null, cmd: BridgeCommand): string {
  const text = existing ?? ''
  const before = parseDoc(text, 'The existing file')
  const servers = serversOf(before) ?? []
  const lines = text.split('\n')
  const { blocks, emptyInline } = layout(lines)
  if (servers.length !== blocks.length)
    throw new Error('This file lists its MCP servers inline (mcp_servers = [...]); add the entry by hand.')

  const mine = servers.flatMap((s, i) => (isOurs(s) ? [i] : []))
  const target = ourEntry(cmd)
  const owns = (k: string): boolean => k in target || REMOTE_KEYS.has(k)
  // Lines keep their own `\r`; ours take the file's line ending.
  const eol = text.includes('\r\n') ? '\r\n' : '\n'
  let merged: string
  if (!mine.length) {
    const kept = emptyInline >= 0 ? lines.filter((_, i) => i !== emptyInline).join('\n') : text
    const sep = kept.length === 0 ? '' : kept.endsWith(eol + eol) ? '' : kept.endsWith(eol) ? eol : eol + eol
    merged = `${kept}${sep}${entryBlock(target).replace(/\n/g, eol)}`
  } else {
    const carried = Object.fromEntries(Object.entries(servers[mine[0]] as Table).filter(([k]) => !owns(k)))
    const out: string[] = []
    let at = 0
    mine.forEach((index, n) => {
      const { start, end } = blocks[index]
      out.push(...lines.slice(at, start))
      if (n === 0)
        out.push(
          ...entryBlock({ ...target, ...carried })
            .trimEnd()
            .split('\n')
            .map((l) => (eol === '\r\n' ? `${l}\r` : l))
        )
      at = end
    })
    out.push(...lines.slice(at))
    merged = `${out.join('\n').replace(/(?:\r?\n)+$/, '')}${eol}`
  }
  assertMerged(before, merged, target, owns, mine.length ? (servers[mine[0]] as Table) : null)
  return merged
}

/**
 * Before anything is written: the result parses, carries exactly one entry of ours with exactly our
 * keys, keeps the other keys that entry had, and leaves the rest of the document as it was.
 */
function assertMerged(
  before: Table,
  merged: string,
  target: Table,
  owns: (k: string) => boolean,
  previous: Table | null
): void {
  const after = parseDoc(merged, 'The merged file')
  const ours = (serversOf(after) ?? []).filter(isOurs) as Table[]
  if (ours.length !== 1) throw new Error('The merged file does not carry our entry as intended.')
  const [entry] = ours
  const pick = (t: Table, keep: (k: string) => boolean): Table =>
    Object.fromEntries(Object.entries(t).filter(([k]) => keep(k)))
  if (stableJson(pick(entry, owns)) !== stableJson(target))
    throw new Error('The merged file does not carry our entry as intended.')
  const others = (k: string): boolean => !owns(k)
  if (stableJson(pick(entry, others)) !== stableJson(previous ? pick(previous, others) : {}))
    throw new Error('The merge would change the other settings of the PrismLCA entry; refused.')
  if (stableJson(withoutOurs(before)) !== stableJson(withoutOurs(after)))
    throw new Error('The merge would change something other than our entry; refused.')
}

/** The document without our entries; an empty servers list counts as none. */
function withoutOurs(doc: Table): Table {
  const out = { ...doc }
  const rest = Array.isArray(out.mcp_servers) ? out.mcp_servers.filter((s) => !isOurs(s)) : out.mcp_servers
  if (Array.isArray(rest) && rest.length === 0) delete out.mcp_servers
  else if (rest !== undefined) out.mcp_servers = rest
  return out
}

/** JSON with sorted keys at every level, so two parses of the same document compare equal. */
function stableJson(v: unknown): string {
  if (Array.isArray(v)) return `[${v.map(stableJson).join(',')}]`
  if (typeof v === 'bigint') return `${v}n`
  if (v && typeof v === 'object' && !(v instanceof Date))
    return `{${Object.keys(v as Table)
      .sort()
      .map((k) => `${JSON.stringify(k)}:${stableJson((v as Table)[k])}`)
      .join(',')}}`
  return JSON.stringify(v instanceof Date ? v.toISOString() : v)
}

/** Does the file carry our entry exactly as we would write it now? (For the "configured" badge.) */
export function vibeHasEntry(existing: string | null, cmd: BridgeCommand): boolean {
  try {
    const target = ourEntry(cmd)
    const ours = (serversOf(parseDoc(existing ?? '', 'The file')) ?? []).filter(isOurs) as Table[]
    return (
      ours.length === 1 && Object.keys(target).every((k) => stableJson(ours[0][k]) === stableJson(target[k]))
    )
  } catch {
    return false
  }
}
