/**
 * What can be done with the checked products: place them in a node, give them a family, mark a proposed
 * family as confirmed (a proposal is in use either way), mark them unclassifiable, or send them back for
 * the next run. Neither an import nor a classification run changes a family or a place set here. Build
 * models starts a batch run over them.
 */
import { useEffect, useMemo, useState } from 'react'

import { orch, type TreeNode } from './api'

interface Props {
  count: number
  nodes: TreeNode[]
  portfolioId: string
  onMove: (nodeId: string | null) => void
  onDecide: (family: string | null, state: 'confirmed' | 'unclassifiable' | 'pending') => void
  onConfirm: () => void
  onBuild: () => void
  /** Why no batch run can start now (one is working, or one is being started), or null. */
  buildBlocked: string | null
  onClear: () => void
}

/** Every node with its path, for the move list ("Personal care › Hair care › Shampoo"). */
export function nodePaths(nodes: TreeNode[]): { id: string; path: string }[] {
  const byId = new Map(nodes.map((n) => [n.id, n]))
  const pathOf = (n: TreeNode): string => {
    const parts: string[] = []
    for (let cur: TreeNode | undefined = n; cur && parts.length < 12; cur = byId.get(cur.parent_id ?? ''))
      parts.unshift(cur.name)
    return parts.join(' › ')
  }
  return nodes.map((n) => ({ id: n.id, path: pathOf(n) })).sort((a, b) => a.path.localeCompare(b.path))
}

export default function SelectionActions(p: Props): JSX.Element {
  const [family, setFamily] = useState('')
  const [families, setFamilies] = useState<string[]>([])
  const [budget, setBudget] = useState<{ run: number; product: number } | null>(null)
  const paths = useMemo(() => nodePaths(p.nodes), [p.nodes])

  useEffect(() => {
    let live = true
    orch
      .families(p.portfolioId)
      .then((r) => live && setFamilies(r.families.map((f) => f.name)))
      .catch(() => undefined)
    orch
      .profile(p.portfolioId)
      .then(
        (r) =>
          live &&
          setBudget({ run: r.body.budget_usd ?? 0, product: r.body.cost_cap_per_product_usd?.pilot ?? 0 })
      )
      .catch(() => undefined)
    return () => {
      live = false
    }
  }, [p.portfolioId])

  const spend = budget
    ? [
        budget.product ? `up to $${budget.product.toFixed(2)} per product` : '',
        budget.run ? `$${budget.run.toFixed(2)} for the run` : ''
      ]
        .filter(Boolean)
        .join(', ')
    : ''

  return (
    <div className="orch-selection" role="toolbar" aria-label="Selected products">
      <b>{p.count} selected</b>
      <select
        className="orch-select"
        aria-label="Move to node"
        value=""
        onChange={(e) => {
          if (e.target.value) p.onMove(e.target.value === '-' ? null : e.target.value)
        }}
      >
        <option value="">Move to…</option>
        {paths.map((n) => (
          <option key={n.id} value={n.id}>
            {n.path}
          </option>
        ))}
        <option value="-">Without a place</option>
      </select>
      <span className="orch-family-set">
        <input
          className="orch-input"
          aria-label="Family"
          placeholder="Family"
          list="orch-families"
          value={family}
          maxLength={60}
          onChange={(e) => setFamily(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === 'Enter' && family.trim()) p.onDecide(family.trim(), 'confirmed')
          }}
        />
        <datalist id="orch-families">
          {families.map((f) => (
            <option key={f} value={f} />
          ))}
        </datalist>
        <button
          className="btn sm"
          disabled={!family.trim()}
          onClick={() => p.onDecide(family.trim(), 'confirmed')}
        >
          Set family
        </button>
      </span>
      <button
        className="btn sm"
        onClick={p.onConfirm}
        title="Mark the family of the selected products as confirmed, also for a new name or category. Runs use a proposed family either way."
      >
        Confirm
      </button>
      <button className="btn sm" onClick={() => p.onDecide(null, 'unclassifiable')}>
        Unclassifiable
      </button>
      <button
        className="btn sm"
        onClick={() => p.onDecide(null, 'pending')}
        title="Clear the family; the next run proposes one again"
      >
        Back to pending
      </button>
      <button
        className="btn sm primary"
        aria-label="Build models"
        disabled={!!p.buildBlocked}
        title={
          p.buildBlocked ??
          'The AI model of the profile builds a life-cycle model for each selected product, unattended, ' +
            `following the profile. It costs money${spend ? ` (${spend})` : ''}: you see what it may spend ` +
            'before it starts, and Pause or Stop now halts it.'
        }
        onClick={p.onBuild}
      >
        Build models
      </button>
      <button className="link-btn" onClick={p.onClear}>
        Clear selection
      </button>
    </div>
  )
}
