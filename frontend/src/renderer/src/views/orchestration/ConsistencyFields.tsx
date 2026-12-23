/**
 * How a batch run keeps a family alike: how many pilots each family builds first, which sales figure makes its best
 * seller the first of them, who releases the family
 * before its followers start (you, or the run itself), how a follower starts — as a copy of the closest released
 * model of its family, or built new with that model beside it to read — and whether products learn from
 * each other's models at all. What a follower may cost stands beside a pilot's cap (BudgetFields).
 */
import type { ProfileBody } from './api'
import { Row } from './ProfileRow'

interface Props {
  draft: ProfileBody
  edit: (patch: Partial<ProfileBody>) => void
  apply: (next?: ProfileBody) => Promise<void>
}

export default function ConsistencyFields({ draft, edit, apply }: Props): JSX.Element {
  const pilots = typeof draft.pilots_per_family === 'number' ? draft.pilots_per_family : 2
  const share = draft.share_precedents !== false
  return (
    <>
      <h4>Pilots and followers</h4>
      <Row
        label="Pilots per family"
        hint="Built first in each family not released before; its other products follow once the family is released. 0 builds every product at once."
      >
        <input
          className="orch-input num"
          type="number"
          min={0}
          max={3}
          step={1}
          aria-label="Pilots per family"
          value={pilots}
          onChange={(e) => edit({ pilots_per_family: Math.round(Number(e.target.value)) })}
          onBlur={() => void apply()}
        />
      </Row>
      <Row
        label="Best seller by"
        hint="Where the product list brings sales figures, a family’s first pilot is its best seller among the typical sizes, or of any size once it makes up two thirds of the family’s sales. The review sample holds the best seller too. This says which figure counts when the list has both. Only the program uses the figures; no AI sees them."
      >
        <select
          className="orch-select"
          aria-label="Best seller by"
          value={draft.best_seller_by === 'revenue' ? 'revenue' : 'units'}
          onChange={(e) => void apply({ ...draft, best_seller_by: e.target.value as 'units' | 'revenue' })}
        >
          <option value="units">units sold</option>
          <option value="revenue">sales revenue</option>
        </select>
      </Row>
      <Row
        label="Release pilots"
        hint="By hand: the run waits after its pilots until you have released each family. Automatically: a family goes on as soon as its pilots are built and checked, whatever their AI review found, and after the start only the budget holds the spending. A family waits for you when a pilot did not end well, scores itself 30 of 100 or less, or gives a result five times or more off a reference value; the others go on."
      >
        <select
          className="orch-select"
          aria-label="Release pilots"
          disabled={!pilots}
          value={draft.pilot_release === 'automatic' ? 'automatic' : 'manual'}
          onChange={(e) => void apply({ ...draft, pilot_release: e.target.value as 'manual' | 'automatic' })}
        >
          <option value="manual">by hand</option>
          <option value="automatic">automatically</option>
        </select>
      </Row>
      <Row
        label="Learn from released models"
        hint="A follower sees the closest released or accepted model of its family: how it is built, its assumptions and the knowledge it used. Off: every product is built from its own data alone."
      >
        <input
          type="checkbox"
          aria-label="Learn from released models"
          checked={share}
          onChange={(e) => void apply({ ...draft, share_precedents: e.target.checked })}
        />
      </Row>
      <Row
        label="Followers start"
        hint="A copy is adapted to the follower's data, and every assumption it came with is checked again; new builds the model from scratch with the other model to read."
      >
        <select
          className="orch-select"
          aria-label="Followers start"
          disabled={!share}
          value={draft.followers_start === 'new' ? 'new' : 'copy'}
          onChange={(e) => void apply({ ...draft, followers_start: e.target.value as 'copy' | 'new' })}
        >
          <option value="copy">as a copy</option>
          <option value="new">new</option>
        </select>
      </Row>
    </>
  )
}
