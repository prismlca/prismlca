/**
 * The figures in the head of the run board, one tile each: the products (finished out of all, with a bar of
 * where the others stand), the money (spent of the budget, and what the working run holds back), the pilot
 * wave (pilots, families, how far built or released) and how many products are built at a time.
 */
import type { RunLive } from '../../../../shared/orchestration'
import { groupCount, TASK_GROUPS, usd, type RunDetail } from './runApi'

/** The groups the products bar shows, in its order, with the colour class of their part. */
const BAR: Array<{ key: string; label: string; part: string }> = [
  { key: 'finished', label: 'finished', part: 'fin' },
  { key: 'attention', label: 'need you', part: 'att' },
  { key: 'working', label: 'building', part: 'wrk' },
  { key: 'waiting', label: 'waiting', part: 'wait' },
  { key: 'other', label: 'taken over or cancelled', part: 'other' }
]

const pct = (n: number, of: number): string => `${of > 0 ? Math.min(100, (n / of) * 100) : 0}%`

function ProductsTile({ run }: { run: RunDetail }): JSX.Element {
  const n = Object.fromEntries(TASK_GROUPS.map((g) => [g.key, groupCount(run.counts, g.states)]))
  const shown = BAR.filter((b) => n[b.key] > 0)
  return (
    <div className="orch-tile" role="group" aria-label="Run progress">
      <div className="orch-tile-label">Products</div>
      <div className="orch-tile-value">
        {n.finished} <small>of {run.total} finished</small>
      </div>
      <div className="orch-bar" aria-hidden="true">
        {shown
          .filter((b) => b.part !== 'wait')
          .map((b) => (
            <i key={b.key} className={b.part} style={{ width: pct(n[b.key], run.total) }} />
          ))}
      </div>
      <div className="orch-legend">
        {shown.map((b) => (
          <span key={b.key}>
            <i className={b.part} />
            {b.key === 'finished' ? b.label : `${n[b.key]} ${b.label}`}
          </span>
        ))}
      </div>
    </div>
  )
}

function CostTile({ run, live }: { run: RunDetail; live: RunLive | null }): JSX.Element {
  const budget = live?.budget.usd ?? run.limits?.budget_usd ?? 0
  const spent = live?.budget.spent ?? run.spent_usd
  const held = live && budget ? live.budget.heldBack : 0
  return (
    <div className="orch-tile" role="group" aria-label="Run cost">
      <div className="orch-tile-label">Cost</div>
      <div className="orch-tile-value">
        {usd(spent)} <small>{budget ? `of ${usd(budget)}` : 'spent'}</small>
      </div>
      {budget ? (
        <div className="orch-bar" aria-hidden="true">
          <i className="fin" style={{ width: pct(spent, budget) }} />
          {held ? <i className="held" style={{ width: pct(held, budget) }} /> : null}
        </div>
      ) : null}
      <div className="orch-tile-sub">
        {live && budget
          ? `${usd(live.budget.heldBack)} held back · at most ${usd(live.workers.now * live.budget.surcharge)} over`
          : budget
            ? `${usd(Math.max(0, budget - spent))} left`
            : 'The run has no budget.'}
      </div>
    </div>
  )
}

function PilotsTile({ run }: { run: RunDetail }): JSX.Element | null {
  const p = run.pilots
  if (!p?.total) return null
  const families = `${p.families} famil${p.families === 1 ? 'y' : 'ies'}`
  return (
    <div className="orch-tile" role="group" aria-label="Pilots">
      <div className="orch-tile-label">Pilots</div>
      <div className="orch-tile-value">
        {p.total} <small>in {families}</small>
      </div>
      <div className="orch-tile-sub">
        {run.phase === 'series' || p.automatic
          ? `${p.released} of ${families} released${p.held ? ` · ${p.held} wait${p.held === 1 ? 's' : ''} for you` : ''}`
          : run.waiting_for_release
            ? 'All built: they wait for your release'
            : `${p.built} of ${p.total} built${p.held ? ` · ${p.held} famil${p.held === 1 ? 'y waits' : 'ies wait'} for you` : ''}`}
      </div>
    </div>
  )
}

function WorkersTile({ run, live }: { run: RunDetail; live: RunLive | null }): JSX.Element | null {
  const started = live?.workers.started ?? run.limits?.workers
  if (!started) return null
  // Fewer at a time than the run started with: the provider was overloaded.
  const now = live && live.workers.now < live.workers.started ? live.workers.now : null
  return (
    <div className="orch-tile" role="group" aria-label="Products at a time">
      <div className="orch-tile-label">At a time</div>
      <div className="orch-tile-value">
        {now !== null ? (
          <>
            {now} <small>of {started}</small>
          </>
        ) : (
          started
        )}
      </div>
      <div className="orch-tile-sub">
        {now !== null ? 'Fewer: the provider was overloaded' : 'products built side by side'}
        {live && live.providerPauseMs > 0
          ? ` · requests wait ${Math.ceil(live.providerPauseMs / 1000)} s for the provider`
          : ''}
      </div>
    </div>
  )
}

export default function RunFigures({ run, live }: { run: RunDetail; live: RunLive | null }): JSX.Element {
  return (
    <div className="orch-tiles">
      <ProductsTile run={run} />
      <CostTile run={run} live={live} />
      <PilotsTile run={run} />
      <WorkersTile run={run} live={live} />
    </div>
  )
}
