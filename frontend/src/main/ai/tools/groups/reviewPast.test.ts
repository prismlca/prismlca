import { describe, expect, it } from 'vitest'
import type { ReviewPast } from '../../unattended'
import type { ToolCtx } from '../context'
import { TOOL_BY_NAME } from '..'
import { inspectedKey } from '../advice/hotspots'

/**
 * In a batch run a model can be older than the chat that reviews it: a copy, or one a work order changes. The
 * review is told what was opened and reviewed before; a dataset nobody ever opened is still named.
 */
const LOG = [
  {
    id: 'r1',
    chat: 'chat-build',
    review: 'Should fix\n[F1] The lid mass is a guess.',
    stale: null,
    resolutions: [
      { id: 'F1', finding: 'lid mass', resolution: 'rejected', reason: 'the data sheet gives 12 g' }
    ]
  }
]

async function dossierOf(past: ReviewPast | undefined, here: string[] = []): Promise<string> {
  let dossier = ''
  const tree = {
    db: 'M',
    c: 'fu',
    n: 'FU',
    shr: 1,
    ch: [
      { db: 'ei', c: 'steel', n: 'steel production', shr: 0.55, ch: [] },
      { db: 'ei', c: 'pp', n: 'polypropylene production', shr: 0.4, ch: [] }
    ]
  }
  const ctx = {
    api: async (_m: string, path: string) => {
      if (path === '/api/v1/model/market-suppliers') return { markets: [] }
      if (path === '/api/v1/calc/contribution') return { tree }
      if (path.startsWith('/api/v1/provenance/review?')) return LOG
      if (path === '/api/v1/provenance/review') return { id: 'r2' }
      return {}
    },
    ui: async () => ({}),
    activeDb: 'M',
    chatId: 'chat-order',
    inspected: new Set(here.map((code) => inspectedKey('ei', code))),
    reviewPast: past,
    review: async (o: { dossier: string }) => {
      dossier = o.dossier
      return { text: 'ok', outcome: 'ok' as const, reasoning_chars: 0, attempts: 1, ms: 1 }
    }
  } as unknown as ToolCtx
  await TOOL_BY_NAME.review_model.run({ code: 'fu', method: ['GWP'] }, ctx)
  return dossier
}

const past = (codes: string[], whole = true): ReviewPast => ({
  opened: async () => ({ datasets: codes.map((code) => ({ database: 'ei', code })), whole })
})
const nobody = (d: string): string => d.split('DATASETS NOBODY LOOKED AT')[1]?.split('\n\n')[0] ?? ''

describe('a review in a batch run and what came before its chat', () => {
  it('does not call a dataset unread that an earlier builder opened, and still names one nobody opened', async () => {
    const d = nobody(await dossierOf(past(['steel'])))
    expect(d).toContain('polypropylene production')
    expect(d).toContain('nor by anyone who built the model before it')
    expect(d).not.toContain('steel production')
  })

  it('counts this chat’s own reads beside the earlier ones', async () => {
    expect(nobody(await dossierOf(past(['steel']), ['pp']))).toBe('')
  })

  it('claims nothing where the record has a hole, and names a missing part where it cannot be had', async () => {
    const hole = await dossierOf(past([], false))
    const failed = await dossierOf({ opened: () => Promise.reject(new Error('gone')) })
    for (const d of [hole, failed]) expect(nobody(d)).toBe('')
    expect(hole).not.toContain('datasets nobody looked at: could not')
    expect(failed).toContain('datasets nobody looked at: could not be collected (gone)')
  })

  it('shows the model’s last review with its answers, run in another chat', async () => {
    const d = await dossierOf(past([]))
    expect(d).toContain(
      'PREVIOUS REVIEW (of this model, before the present assistant took it up to change it)'
    )
    expect(d).toContain('F1 rejected: lid mass — the data sheet gives 12 g')
  })

  it('leaves a chat as it was: its own reads and its own reviews only', async () => {
    const d = await dossierOf(undefined)
    expect(nobody(d)).toContain('steel production')
    expect(nobody(d)).not.toContain('nor by anyone')
    expect(d).not.toContain('PREVIOUS REVIEW')
  })
})
