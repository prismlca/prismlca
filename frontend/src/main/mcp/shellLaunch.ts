/**
 * Starting the app from the bridge on Windows: through the desktop shell, so the app never becomes
 * part of the client's process job.
 *
 * Clients built on the MCP Python SDK (Mistral Vibe among them) put every stdio server into a
 * Windows job object that kills all its members when the client closes it. The client closes it at
 * the end of each session, even after the bridge has exited cleanly. Every process the bridge
 * creates joins that job, and the job allows no breakaway. An app the bridge started directly would
 * vanish with the session that started it, together with the window the user may be working in.
 *
 * Explorer, the shell people start programs from, runs outside any client's job. A new explorer.exe
 * hands its request to the running shell and exits, and the shell starts the shortcut's target the
 * way a Start-menu click does: outside the client's job, with the desktop's environment rather than
 * the client's reduced one. The shortcut carries the command line, because explorer passes no
 * arguments to a program it is handed directly.
 *
 * Explorer reports nothing back, so the app started this way leaves a marker the moment it runs.
 * Wherever the shell route cannot be used or does not lead to the app, the bridge starts the app
 * directly, as on the other platforms: worse lifetime under such a client, but never no app.
 * Windows-only paths throughout (`win32`), so the module reads the same under test on any platform.
 */
import type { ChildProcess, SpawnOptions } from 'node:child_process'
import { writeFileSync } from 'node:fs'
import { win32 } from 'node:path'

/** The subset of Electron's `shell.writeShortcutLink` options used here. */
export interface ShortcutSpec {
  target: string
  args: string
  cwd: string
  description: string
}

export interface ShellLaunchDeps {
  /** Electron's `shell.writeShortcutLink(path, 'create', spec)`; false when Windows refused. */
  writeShortcut: (path: string, spec: ShortcutSpec) => boolean
  spawn: (command: string, args: string[], options: SpawnOptions) => ChildProcess
  exists: (path: string) => boolean
  sleep: (ms: number) => Promise<void>
  /** The bridge's environment: where `%SystemRoot%` and the app's own overrides are read. */
  env: NodeJS.ProcessEnv
  /** Variables besides `PRISM_*` the app reads from its environment: the provider keys (secrets.ts). */
  appEnvVars: readonly string[]
  /** Makes the launch's file names unique: two bridges may start the app at once. */
  stamp: string
  /** How long the app has to leave its marker. */
  waitMs?: number
}

/** Given to the app on the shell route only; the app answers with its marker (markShellLaunch). */
const LAUNCH_ID_FLAG = '--bridge-launch-id='
const STAMP = /^[\w-]{1,64}$/
/** Explorer hands over in well under a second, and Electron runs its main script within a few. A cold
 *  first start under a virus scan is slower: then both routes start the app, and the loser of the
 *  single-instance lock leaves. */
export const SHELL_START_WAIT_MS = 15_000

/** The marker an app started through the shell leaves in `dir`, the user-data folder of both. */
export function startedMarker(dir: string, stamp: string): string {
  return win32.join(dir, `mcp-launch-${stamp}.started`)
}

/**
 * In the app, first thing: tell the bridge that explorer did start it, before the single-instance
 * lock decides whether this process stays. Only a well-formed id, and only into the user-data folder.
 */
export function markShellLaunch(
  argv: readonly string[],
  dir: string,
  write: (path: string, data: string) => void = writeFileSync
): void {
  const stamp = argv.find((a) => a.startsWith(LAUNCH_ID_FLAG))?.slice(LAUNCH_ID_FLAG.length)
  if (!stamp || !STAMP.test(stamp)) return
  try {
    write(startedMarker(dir, stamp), `${process.pid}\n`)
  } catch {
    // The bridge then starts the app directly as well; one of the two loses the lock and leaves.
  }
}

/**
 * One argument as the Windows C runtime and Chromium (CommandLineToArgvW) read it back: verbatim
 * when it needs no quoting; otherwise in quotes, with the backslashes before a quote and at the
 * end doubled, so they stay literal.
 */
function quoteArg(arg: string): string {
  if (arg !== '' && !/[\s"]/.test(arg)) return arg
  let out = '"'
  let slashes = 0
  for (const ch of arg) {
    if (ch === '\\') {
      slashes++
      continue
    }
    out += ch === '"' ? '\\'.repeat(slashes * 2 + 1) + '"' : '\\'.repeat(slashes) + ch
    slashes = 0
  }
  return out + '\\'.repeat(slashes * 2) + '"'
}

/** A command line for a shortcut's arguments field, parsed back into exactly `args`. */
export function windowsCommandLine(args: readonly string[]): string {
  return args.map(quoteArg).join(' ')
}

/**
 * Settings that reach the app only through the environment: everything the backend reads with the
 * `PRISM_` prefix (data directory, Brightway directory and more) and the provider keys, which beat
 * the stored ones. Explorer starts the app with the desktop's environment, where a value the client
 * set for this server does not exist. Names only: a key's value never goes into a log line.
 */
function envOnlySettings(env: NodeJS.ProcessEnv, appEnvVars: readonly string[]): string[] {
  const named = new Set(appEnvVars.map((n) => n.toUpperCase()))
  return Object.keys(env).filter(
    (k) => env[k] !== undefined && (/^PRISM_/i.test(k) || named.has(k.toUpperCase()))
  )
}

/** Writes the shortcut and starts explorer on it; resolves once explorer runs. */
function openThroughExplorer(
  cmd: { command: string; args: readonly string[] },
  dir: string,
  deps: ShellLaunchDeps
): Promise<void> {
  const shortcut = win32.join(dir, `mcp-launch-${deps.stamp}.lnk`)
  const written = deps.writeShortcut(shortcut, {
    target: cmd.command,
    args: windowsCommandLine([...cmd.args, `${LAUNCH_ID_FLAG}${deps.stamp}`]),
    cwd: dir,
    description: 'PrismLCA, started for an MCP client'
  })
  if (!written) return Promise.reject(new Error(`Windows did not write the shortcut ${shortcut}`))
  const explorer = win32.join(deps.env.SystemRoot || 'C:\\Windows', 'explorer.exe')
  return new Promise((resolve, reject) => {
    const child = deps.spawn(explorer, [shortcut], { detached: true, stdio: 'ignore', windowsHide: true })
    child.once('spawn', () => {
      child.unref()
      resolve()
    })
    child.once('error', (e) => reject(new Error(`${explorer} could not be started: ${e.message}`)))
  })
}

/**
 * Starts the app through explorer. Resolves with null once the app has left its marker, or with the
 * reason the bridge has to start it directly instead. Explorer's exit code means nothing (it
 * returns 1 after handing the request to the running shell); whether the app comes up is the
 * endpoint's question, which the bridge keeps polling.
 */
export async function startThroughShell(
  cmd: { command: string; args: readonly string[] },
  dir: string,
  deps: ShellLaunchDeps
): Promise<string | null> {
  const settings = envOnlySettings(deps.env, deps.appEnvVars)
  if (settings.length > 0)
    return `${settings.join(', ')} ${settings.length === 1 ? 'is' : 'are'} set for this server, and explorer would not pass ${settings.length === 1 ? 'it' : 'them'} on`
  try {
    await openThroughExplorer(cmd, dir, deps)
  } catch (e) {
    return e instanceof Error ? e.message : String(e)
  }
  const marker = startedMarker(dir, deps.stamp)
  const waitMs = deps.waitMs ?? SHELL_START_WAIT_MS
  for (let waited = 0; ; waited += 250) {
    if (deps.exists(marker)) return null
    if (waited >= waitMs) return `explorer did not start PrismLCA within ${Math.round(waitMs / 1000)} s`
    await deps.sleep(250)
  }
}
