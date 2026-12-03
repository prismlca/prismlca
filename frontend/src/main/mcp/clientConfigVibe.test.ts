import { describe, expect, it } from 'vitest'
import { parse } from 'smol-toml'

import { mergeVibeToml, vibeHasEntry, vibeServerName, vibeSnippet } from './clientConfigVibe'

/** A user name with a space: the case a command written as one string would break. */
const exe = 'C:\\Users\\First Last\\AppData\\Local\\Programs\\PrismLCA\\PrismLCA.exe'
const cmd = { command: exe, args: ['--mcp-proxy'] }

type Server = Record<string, unknown>
const servers = (text: string): Server[] => (parse(text).mcp_servers ?? []) as Server[]
const ours = (text: string): Server[] => servers(text).filter((s) => vibeServerName(s.name) === 'prismlca')

const ENTRY = {
  name: 'prismlca',
  transport: 'stdio',
  command: [exe],
  args: ['--mcp-proxy'],
  startup_timeout_sec: 30,
  tool_timeout_sec: 1900
}

describe('vibeSnippet', () => {
  it('writes the command as a one-element list, so Vibe never splits the path at its space', () => {
    const snippet = vibeSnippet(cmd)
    expect(snippet.startsWith('[[mcp_servers]]\n')).toBe(true)
    expect(snippet).toContain(
      'command = ["C:\\\\Users\\\\First Last\\\\AppData\\\\Local\\\\Programs\\\\PrismLCA\\\\PrismLCA.exe"]'
    )
    expect(servers(snippet)).toEqual([ENTRY])
  })

  it('carries an environment when the bridge needs one', () => {
    const [entry] = servers(vibeSnippet({ ...cmd, env: { DISPLAY: ':0' } }))
    expect(entry.env).toEqual({ DISPLAY: ':0' })
  })
})

describe('mergeVibeToml', () => {
  it('turns a missing or empty file into one holding only our entry', () => {
    expect(mergeVibeToml(null, cmd)).toBe(vibeSnippet(cmd))
    expect(mergeVibeToml('', cmd)).toBe(vibeSnippet(cmd))
    expect(mergeVibeToml('\n\n', cmd).endsWith(vibeSnippet(cmd))).toBe(true)
  })

  it('appends our entry and leaves the settings, comments and other servers as they were', () => {
    const before = [
      '# my settings',
      'active_model = "devstral"',
      '',
      '[[mcp_servers]]',
      'name = "fetch_server" # fetches',
      'transport = "stdio"',
      'command = "uvx"',
      'args = ["mcp-server-fetch"]',
      '',
      '[mcp_servers.env]',
      'DEBUG = "1"',
      '',
      '[tools.fetch_server_get]',
      'permission = "always"',
      ''
    ].join('\n')
    const merged = mergeVibeToml(before, cmd)
    expect(merged.startsWith(before)).toBe(true)
    expect(servers(merged).map((s) => s.name)).toEqual(['fetch_server', 'prismlca'])
    expect(ours(merged)).toEqual([ENTRY])
    expect(parse(merged).tools).toEqual({ fetch_server_get: { permission: 'always' } })
  })

  it('rebuilds our entry in place, keeps what Vibe wrote into it, and keeps the comment of the next entry', () => {
    const before = [
      '[[mcp_servers]]',
      'name = "first"',
      'transport = "http"',
      'url = "http://localhost:8000"',
      '',
      '[[mcp_servers]]',
      'name = "prismlca"',
      'transport = "stdio"',
      'command = "C:\\\\Old\\\\PrismLCA.exe --mcp-proxy"',
      'disabled_tools = ["delete_model"]',
      'disabled = false',
      'tool_timeout_sec = 60',
      '',
      '# the last one',
      '[[mcp_servers]]',
      'name = "last"',
      'transport = "stdio"',
      'command = "last"',
      ''
    ].join('\n')
    const merged = mergeVibeToml(before, cmd)
    expect(servers(merged).map((s) => s.name)).toEqual(['first', 'prismlca', 'last'])
    expect(ours(merged)).toEqual([{ ...ENTRY, disabled_tools: ['delete_model'], disabled: false }])
    expect(merged).toContain('# the last one\n[[mcp_servers]]\nname = "last"')
    expect(merged).not.toContain('C:\\\\Old')
  })

  it('leaves one entry of ours where Vibe would see two names that are the same to it', () => {
    const before = [
      '[[mcp_servers]]',
      'name = "prismlca"',
      'transport = "stdio"',
      'command = "a"',
      '',
      '[[mcp_servers]]',
      'name = "prismlca-"',
      'transport = "stdio"',
      'command = "b"',
      ''
    ].join('\n')
    expect(ours(mergeVibeToml(before, cmd))).toEqual([ENTRY])
  })

  it('drops the remote settings of an entry that pointed at a URL before, its auth table included', () => {
    const before = [
      '[[mcp_servers]]',
      'name = "prismlca"',
      'transport = "streamable-http"',
      'url = "http://127.0.0.1:4321/mcp"',
      'prompt = "LCA tools"',
      '',
      '[mcp_servers.auth]',
      'type = "static"',
      'api_key_env = "PRISM_TOKEN"',
      ''
    ].join('\n')
    expect(ours(mergeVibeToml(before, cmd))).toEqual([{ ...ENTRY, prompt: 'LCA tools' }])
  })

  it('keeps an environment the user gave our entry, as an inline table inside it', () => {
    const before = [
      '[[mcp_servers]]',
      'name = "prismlca"',
      'transport = "stdio"',
      'command = "x"',
      '',
      '[mcp_servers.env]',
      'HTTPS_PROXY = "http://proxy:8080"',
      ''
    ].join('\n')
    const merged = mergeVibeToml(before, cmd)
    expect(ours(merged)).toEqual([{ ...ENTRY, env: { HTTPS_PROXY: 'http://proxy:8080' } }])
    expect(merged).not.toContain('[mcp_servers.env]')
  })

  it('carries line breaks and control characters in the values it keeps', () => {
    const before = [
      '[[mcp_servers]]',
      'name = "prismlca"',
      'transport = "stdio"',
      'command = "old.exe"',
      'prompt = """First line',
      'Second line"""',
      'env = { NOTE = "a\\tb" }',
      ''
    ].join('\n')
    expect(ours(mergeVibeToml(before, cmd))).toEqual([
      { ...ENTRY, prompt: 'First line\nSecond line', env: { NOTE: 'a\tb' } }
    ])
  })

  it('replaces an empty inline list, which TOML would not let a [[mcp_servers]] extend', () => {
    const merged = mergeVibeToml('mcp_servers = []\nactive_model = "devstral"\n', cmd)
    expect(ours(merged)).toEqual([ENTRY])
    expect(parse(merged).active_model).toBe('devstral')
  })

  it('takes a header inside a multi-line string for text', () => {
    const before = ['prompt = """', '[[mcp_servers]]', 'name = "prismlca"', '"""', ''].join('\n')
    const merged = mergeVibeToml(before, cmd)
    expect(parse(merged).prompt).toBe('[[mcp_servers]]\nname = "prismlca"\n')
    expect(ours(merged)).toEqual([ENTRY])
  })

  it('reads and keeps Windows line endings, a commented header included', () => {
    const before = [
      '# mine',
      '[[mcp_servers]] # the fetch server',
      'name = "fetch"',
      'transport = "stdio"',
      'command = "uvx"',
      '',
      '# ours',
      '[[mcp_servers]] # PrismLCA',
      'name = "prismlca"',
      'transport = "stdio"',
      'command = "x"',
      'disabled = true',
      '',
      '# tool rights',
      '[tools.fetch_get]',
      'permission = "always"',
      ''
    ].join('\r\n')
    const merged = mergeVibeToml(before, cmd)
    expect(ours(merged)).toEqual([{ ...ENTRY, disabled: true }])
    expect(merged.replace(/\r\n/g, '')).not.toContain('\n')
    expect(merged).toContain('\r\n# tool rights\r\n[tools.fetch_get]\r\n')
    const appended = mergeVibeToml('active_model = "devstral"\r\n', cmd)
    expect(appended.replace(/\r\n/g, '')).not.toContain('\n')
    expect(ours(appended)).toEqual([ENTRY])
  })

  it('gives the same file when run twice', () => {
    const once = mergeVibeToml('[[mcp_servers]]\nname = "fetch"\ntransport = "stdio"\ncommand = "uvx"\n', cmd)
    expect(mergeVibeToml(once, cmd)).toBe(once)
  })

  it('refuses what it cannot edit as lines, and what is not TOML', () => {
    expect(() =>
      mergeVibeToml('mcp_servers = [{ name = "fetch", transport = "stdio", command = "uvx" }]\n', cmd)
    ).toThrow(/inline/)
    expect(() => mergeVibeToml('[mcp_servers.fetch]\ncommand = "uvx"\n', cmd)).toThrow(/not a list/)
    expect(() => mergeVibeToml('active_model = \n', cmd)).toThrow(/not valid TOML/)
    expect(() =>
      mergeVibeToml(
        '[[mcp_servers]]\nname = "prismlca"\ntransport = "stdio"\ncommand = "x"\nsince = 2026-12-03\n',
        cmd
      )
    ).toThrow(/cannot be carried over/)
  })
})

describe('vibeHasEntry', () => {
  it('is true only for our entry as we would write it now', () => {
    expect(vibeHasEntry(mergeVibeToml(null, cmd), cmd)).toBe(true)
    expect(vibeHasEntry(null, cmd)).toBe(false)
    expect(
      vibeHasEntry('[[mcp_servers]]\nname = "prismlca"\ntransport = "stdio"\ncommand = "x"\n', cmd)
    ).toBe(false)
    expect(vibeHasEntry(mergeVibeToml(null, cmd), { ...cmd, command: 'D:\\PrismLCA.exe' })).toBe(false)
    expect(vibeHasEntry('not toml = = 1', cmd)).toBe(false)
  })
})
