import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { describe, expect, it, vi } from 'vitest'
import { renderWithPrism } from '../test/render'
import ExternalAgentsSettings from './ExternalAgentsSettings'

const running = { enabled: true, running: true, url: 'http://127.0.0.1:4321/mcp', token: 't', sessions: [] }
const clients = [
  {
    id: 'claude-code',
    label: 'Claude Code',
    configHint: '~/.claude.json (user scope)',
    configPath: '/home/u/.claude.json',
    exists: true,
    configured: false,
    snippet: 'claude mcp add --scope user prismlca -- /opt/PrismLCA/prismlca --mcp-proxy',
    proposed: '{\n  "mcpServers": {\n    "prismlca": {}\n  }\n}\n'
  },
  {
    id: 'codex',
    label: 'Codex (CLI and app)',
    configHint: '~/.codex/config.toml',
    configPath: '/home/u/.codex/config.toml',
    exists: false,
    configured: false,
    snippet: '[mcp_servers.prismlca]\ncommand = "/opt/PrismLCA/prismlca"',
    proposed: '[mcp_servers.prismlca]\ncommand = "/opt/PrismLCA/prismlca"\n'
  }
]

describe('ExternalAgentsSettings', () => {
  it('shows the clients while the server is on, previews a change, and writes it on click', async () => {
    const user = userEvent.setup()
    const configureClient = vi.fn(async () => ({
      ok: true,
      path: '/home/u/.claude.json',
      backup: '/home/u/.claude.json.bak-1'
    }))
    const testConnection = vi.fn(async () => ({ ok: true, tools: 49, version: '0.8.0', ms: 812 }))
    renderWithPrism(<ExternalAgentsSettings />, {
      overrides: {
        mcp: { status: async () => running, clients: async () => clients, configureClient, testConnection }
      }
    })
    expect(await screen.findByText(/Listening on http:\/\/127\.0\.0\.1:4321\/mcp/)).toBeInTheDocument()
    expect(await screen.findByText('Claude Code')).toBeInTheDocument()
    // Nothing is written before the preview has been shown and confirmed.
    await user.click(screen.getAllByRole('button', { name: 'Configure…' })[0])
    expect(screen.getByLabelText('Claude Code proposed configuration')).toHaveTextContent('"prismlca"')
    // Every code box carries its own Copy all, top right.
    expect(screen.getAllByRole('button', { name: 'Copy all' }).length).toBeGreaterThan(0)
    expect(configureClient).not.toHaveBeenCalled()
    await user.click(screen.getByRole('button', { name: 'Write to Claude Code’s configuration' }))
    expect(configureClient).toHaveBeenCalledWith('claude-code', {
      path: clients[0].configPath,
      proposed: clients[0].proposed
    })
    expect(await screen.findByText(/Written to \/home\/u\/\.claude\.json \(backup:/)).toBeInTheDocument()
    // The connection test reports what the bridge answered.
    await user.click(screen.getByRole('button', { name: 'Test connection' }))
    expect(await screen.findByRole('status')).toHaveTextContent('49 tools, PrismLCA 0.8.0, 812 ms')
    expect(testConnection).toHaveBeenCalled()
  })

  it('says under a client what its entry reaches, when the client brings a note', async () => {
    const vibe = {
      id: 'mistral-vibe',
      label: 'Mistral Vibe',
      configHint: '%USERPROFILE%\\.vibe\\config.toml',
      note: 'Reaches Code sessions in Vibe Desktop.',
      configPath: 'C:\\Users\\u\\.vibe\\config.toml',
      exists: false,
      configured: false,
      snippet: '[[mcp_servers]]\nname = "prismlca"',
      proposed: '[[mcp_servers]]\nname = "prismlca"\n'
    }
    renderWithPrism(<ExternalAgentsSettings />, {
      overrides: { mcp: { status: async () => running, clients: async () => [...clients, vibe] } }
    })
    expect(await screen.findByText('Mistral Vibe')).toBeInTheDocument()
    expect(screen.getByText('Reaches Code sessions in Vibe Desktop.')).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Configure…' })).toHaveLength(3)
  })

  it('hides the client list while the server is off', async () => {
    renderWithPrism(<ExternalAgentsSettings />, {
      overrides: {
        mcp: {
          status: async () => ({ ...running, enabled: false, running: false }),
          clients: async () => clients
        }
      }
    })
    expect(
      await screen.findByRole('checkbox', { name: /Let external agents drive PrismLCA/ })
    ).not.toBeChecked()
    expect(screen.queryByText('Claude Code')).not.toBeInTheDocument()
  })

  it('lets report writing be switched off on its own, and starts with it on', async () => {
    const user = userEvent.setup()
    const { prism } = renderWithPrism(<ExternalAgentsSettings />, {
      overrides: { mcp: { status: async () => running, clients: async () => clients } }
    })
    const box = await screen.findByRole('checkbox', { name: 'External agents may write report text' })
    expect(box).toBeChecked()
    // The sentence at the switch says how text an agent wrote is taken back.
    expect(screen.getByText(/stays under “Earlier\s+wording” in the chapter editor/)).toBeInTheDocument()
    await user.click(box)
    await waitFor(() => expect(prism.settings.mcpReportEdit).toBe(false))
    expect(box).not.toBeChecked()
  })
})
