/**
 * Outdated models given back to review without a run (backend orchestration/returning.py), from the review queue:
 * the whole Outdated group after a question that says how many go and why the others stay, or one model at once.
 * Only a model whose indicators changed, or that was edited outside a run, goes; the backend reads that again for
 * each. The run that calculates them is started by the main process (main/orchestration/workOrderIpc.ts), shows on
 * the Runs tab and reserves the workspace while it works, like any run.
 */
import type { ConfirmSpec } from '../ConfirmDialog'
import { reviewApi, type BackPreview } from './reviewApi'

interface Deps {
  portfolioId: string
  /** Runs an action with the queue busy, and reads the queue again afterwards. */
  run: (fn: () => Promise<void>) => void
  confirm: (spec: ConfirmSpec) => void
  say: (lines: string[]) => void
}

const models = (n: number): string => `${n.toLocaleString('en')} model${n === 1 ? '' : 's'}`

/** Why the models that stay outdated stay, one line per reason. */
export function stayLines(p: BackPreview): string[] {
  return p.why.map((w) => `${models(w.models)}: ${w.reason}.`)
}

/** The question before the whole group goes back. */
export function backQuestion(p: BackPreview): Omit<ConfirmSpec, 'onConfirm'> {
  const stay = p.stay
    ? ` ${models(p.stay)} ${p.stay === 1 ? 'stays' : 'stay'} outdated, because only a new run answers what changed: ` +
      p.why.map((w) => `${w.reason} (${w.models.toLocaleString('en')})`).join('; ') +
      '.'
    : ''
  return {
    title: `Send ${models(p.back)} back to review?`,
    message:
      `${p.back === 1 ? 'It is' : 'They are'} calculated again as ${p.back === 1 ? 'it is' : 'they are'}, ` +
      'without AI: only the indicators changed since the build, or someone edited the model outside a run.' +
      stay +
      ' Back in review, they wait under “Back without a run”: accept them one by one or as a selection; ' +
      '“Accept all green” leaves them out. While the run calculates them, the workspace is reserved.',
    confirmLabel: `Send ${p.back.toLocaleString('en')} back`
  }
}

export function backActions({ portfolioId, run, confirm, say }: Deps): {
  askAll: () => void
  one: (bindingId: string) => void
} {
  const start = async (ids: string[] | null, n: number): Promise<void> => {
    const res = await window.prism.orchestration.backToReview(portfolioId, ids)
    say(
      res.error
        ? [`The run that calculates ${n === 1 ? 'it' : 'them'} again did not start: ${res.error}`]
        : [`${models(n)} calculated again for review: follow the run on the Runs tab.`]
    )
  }
  return {
    askAll: () =>
      run(async () => {
        const p = await reviewApi.backPreview(portfolioId)
        if (!p.back) {
          say([
            'No outdated model goes back to review without a run.',
            ...stayLines(p),
            'A new run rebuilds them.'
          ])
          return
        }
        confirm({ ...backQuestion(p), onConfirm: () => run(() => start(null, p.back)) })
      }),
    one: (bindingId) =>
      run(async () => {
        const p = await reviewApi.backPreview(portfolioId, [bindingId])
        if (!p.back) {
          say([
            `Not back without a run: ${p.why[0]?.reason ?? 'it is no longer outdated'}. A new run rebuilds it.`
          ])
          return
        }
        await start([bindingId], 1)
      })
  }
}
