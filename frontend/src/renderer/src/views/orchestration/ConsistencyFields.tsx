/**
 * How a batch run keeps a family alike: how many pilots each family builds first (you look at them and
 * release the family before its followers start), how a follower starts — as a copy of the closest released
 * model of its family, or built new with that model beside it to read — whether products learn from each
 * other's models at all, and what a follower may cost.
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
        hint="Built first in each family not released before; the run then waits until you release the family. 0 builds every product at once."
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
      <Row
        label="Cost cap per follower (USD)"
        hint="What building one follower's model may cost, over all its attempts. With no pilots per family, every product is a follower."
      >
        <input
          className="orch-input num"
          type="number"
          min={0}
          step={0.5}
          aria-label="Cost cap per follower in USD"
          value={draft.cost_cap_per_product_usd.follower}
          onChange={(e) =>
            edit({
              cost_cap_per_product_usd: {
                ...draft.cost_cap_per_product_usd,
                follower: Number(e.target.value)
              }
            })
          }
          onBlur={() => void apply()}
        />
      </Row>
    </>
  )
}
