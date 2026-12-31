/**
 * The decisions the review queue holds: questions several products wait for, answered once with a text, and
 * reports of products in the wrong family, answered by moving or keeping them.
 */
import DecisionGroup from './DecisionGroup'
import FamilyReport from './FamilyReport'
import { keptLine, movedLine } from './familyOutcome'
import { reviewApi, type DecisionGroup as Group } from './reviewApi'

interface Props {
  decisions: Group[]
  portfolioId: string
  busy: boolean
  /** Runs an answer as the queue runs its actions: busy while it works, the queue loaded again after. */
  run: (fn: () => Promise<void>) => void
  say: (lines: string[]) => void
}

export default function QueueDecisions({ decisions, portfolioId, busy, run, say }: Props): JSX.Element {
  return (
    <section className="orch-board-section" aria-label="Decisions">
      <h4>Decisions ({decisions.length})</h4>
      <p className="hint-sm">
        One answer settles every product that waits for it; their run goes on when you resume it.
      </p>
      <ul className="orch-decisions">
        {decisions.map((g) =>
          g.report ? (
            <FamilyReport
              key={g.group_id}
              group={g}
              portfolioId={portfolioId}
              busy={busy}
              onMove={(id, family) =>
                run(async () => {
                  const res = await reviewApi.answerFamily(portfolioId, id, 'move', family)
                  say([movedLine(id, res)])
                })
              }
              onKeep={(id) =>
                run(async () => {
                  const res = await reviewApi.answerFamily(portfolioId, id, 'keep')
                  say([keptLine(id, res)])
                })
              }
            />
          ) : (
            <DecisionGroup
              key={g.group_id}
              group={g}
              busy={busy}
              onAnswer={(id, text, save, verdicts) =>
                run(async () => {
                  const res = await reviewApi.answer(portfolioId, id, text, save, verdicts)
                  say([
                    `${id} answered for ${res.answered.length} product${res.answered.length === 1 ? '' : 's'}` +
                      (res.knowledge ? `, saved as ${res.knowledge.id}.` : '.')
                  ])
                })
              }
            />
          )
        )}
      </ul>
    </section>
  )
}
